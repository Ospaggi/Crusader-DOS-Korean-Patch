from __future__ import annotations
import struct
from collections import Counter
from pathlib import Path

from shape_tools import (Frame, TRANSPARENT, read_flx, write_flx,
                         decode_font_shape, encode_font_shape)
from catalog_io import load_catalog

# Original v1.23 NE executable layout used by the supported hash.
NE_SEG_ITEM = 51
NE_SEG_FONT_TEXT = 100
NE_SEG_TEXT_CORE = 89
NE_SEG_TERMINAL = 117
NE_SEG_FMV = 143
NE_SEG_FMV_PARSER = 144
NE_SEG_DATA = 145
NE_SEG_RESOURCE_CACHE = 15
NE_SEG_FMV_CALLERS = 22
NE_SEG_FMV_CALLERS_ALT = 126
NE_SEG_FMV_CALLERS_SPECIAL = 128
STATE_PENDING = 0x8E10
STATE_FRAME = 0x8E11       # exact expected trail byte for the currently primed DBCS pair
STATE_LEAD = 0x8E13        # reserved compatibility scratch (unused in v0.10.17)
STATE_LAST_RAW = 0x8E14    # reserved compatibility scratch (unused in v0.10.17)
STATE_WRAP = 0x8E15        # reserved compatibility scratch (unused in v0.10.17)
# Dedicated terminal scan state.  Keeping these separate from the generic
# CAFont DBCS decoder is important: the terminal redraws its visible byte
# range every tick, so sharing one pending byte with ordinary text caused
# stale-state boxes and, in v0.10.0, an unsafe control-flow adapter.
STATE_TERM_SCAN = 0x8E16
STATE_TERM_DRAW = 0x8E17
STATE_PREFLIGHT = 0x8E18
STATE_SIZE = 9
BLANK_FRAME = 256
KOREAN_FRAME_BASE = 257
FONT_OBJECTS = (0,1,2,3,4,5,6,7,12,13,14,15,16,17)
FMV_FONT_OBJECT = 4  # full-screen/timed FLIC subtitle CAFont
OVERLAY_FMV_FONT_OBJECT = 18  # stock-empty slot; MonaS10 10x10 opening font used by the existing 143:4060 selector path

# CAFont DBCS design hardened in v0.10.31; unified runtime map + exact-pair consumption.
#
# The important invariant is that CAFont itself NEVER guesses that a high byte
# starts Korean text.  Stock Crusader has legitimate single-byte glyphs in the
# 0x80..0xFF range.  Only string scanners that can inspect BOTH adjacent bytes
# are allowed to recognize a custom Korean pair and prime STATE_PENDING.
#
# Metrics lookups are non-mutating: with STATE_PENDING set they return the
# mapped Korean frame (257..999) but leave STATE_PENDING intact.  The actual
# draw lookup consumes STATE_PENDING exactly once.  This removes the old
# raw-byte/frame cache entirely, so repeated item pickups/terminal redraws
# cannot reuse a stale frame from an earlier string.


def _patch_short(b:bytearray, pos:int, target:int, base:int)->None:
    disp=target-(base+pos+2)
    if not -128<=disp<=127:
        raise ValueError('short branch out of range')
    b[pos+1]=disp & 0xff


def _emit_map_pending_body(b:bytearray, base:int, *, consume:bool)->None:
    """Append exact-pair frame mapping with raw byte already saved in DL.

    STATE_PENDING alone is not sufficient: older builds could leave a validated
    lead armed and a later unrelated CAFont lookup could accidentally consume a
    different high byte as its trail.  STATE_FRAME now stores the exact trail
    byte that was validated by the string scanner.  A custom frame is returned
    only when both the lead and this exact raw trail match.  Metrics peeks do not
    consume the pair; the actual draw consumes both bytes of state exactly once.
    """
    # AX currently has AH=0, AL=raw.  BL receives the explicitly primed lead.
    b.extend(bytes.fromhex('8a1e108e'))          # mov bl,[STATE_PENDING]
    b.extend(bytes.fromhex('80fb00'))            # cmp bl,0
    j_raw=len(b); b.extend(b'\x74\x00')         # je raw
    b.extend(bytes.fromhex('3a16118e'))          # cmp dl,[STATE_FRAME] exact trail?
    j_raw_mismatch=len(b); b.extend(b'\x75\x00') # jne raw
    b.extend(bytes.fromhex('80fb80'))            # cmp bl,80h
    j_bad1=len(b); b.extend(b'\x72\x00')        # jb bad
    b.extend(bytes.fromhex('80fb85'))            # cmp bl,85h
    j_bad2=len(b); b.extend(b'\x77\x00')        # ja bad
    b.extend(bytes.fromhex('80fa80'))            # cmp dl,80h
    j_bad3=len(b); b.extend(b'\x72\x00')        # jb bad
    b.extend(bytes.fromhex('80fb85'))            # cmp bl,85h
    j_compute=len(b); b.extend(b'\x75\x00')     # jne compute
    b.extend(bytes.fromhex('80fae6'))            # cmp dl,e6h
    j_bad4=len(b); b.extend(b'\x77\x00')        # ja bad
    compute=base+len(b)
    b.extend(bytes.fromhex('88d8'))              # mov al,bl
    b.extend(bytes.fromhex('2c80'))              # sub al,80h
    b.extend(bytes.fromhex('30e4'))              # xor ah,ah
    b.extend(bytes.fromhex('b107'))              # mov cl,7
    b.extend(bytes.fromhex('d3e0'))              # shl ax,cl
    b.extend(bytes.fromhex('30ff'))              # xor bh,bh
    b.extend(bytes.fromhex('88d3'))              # mov bl,dl
    b.extend(bytes.fromhex('80eb80'))            # sub bl,80h
    b.extend(bytes.fromhex('01d8'))              # add ax,bx
    b.extend(bytes.fromhex('050101'))            # add ax,257
    b.extend(bytes.fromhex('3de703'))            # cmp ax,999
    j_bad5=len(b); b.extend(b'\x77\x00')        # ja bad
    j_done_from_compute=len(b); b.extend(b'\xeb\x00')
    bad=base+len(b)
    b.extend(bytes.fromhex('b80001'))            # mov ax,256 (safe blank)
    j_done_from_bad=len(b); b.extend(b'\xeb\x00')
    raw=base+len(b)
    b.extend(bytes.fromhex('88d0'))              # mov al,dl
    b.extend(bytes.fromhex('30e4'))              # xor ah,ah
    done=base+len(b)
    if consume:
        b.extend(bytes.fromhex('c606108e00'))    # STATE_PENDING=0
        b.extend(bytes.fromhex('c606118e00'))    # STATE_FRAME(expected trail)=0
    # Patch all short branches.
    _patch_short(b,j_raw,raw,base)
    _patch_short(b,j_raw_mismatch,raw,base)
    for pos in (j_bad1,j_bad2,j_bad3,j_bad4,j_bad5):
        _patch_short(b,pos,bad,base)
    _patch_short(b,j_compute,compute,base)
    _patch_short(b,j_done_from_compute,done,base)
    _patch_short(b,j_done_from_bad,done,base)


def _build_seg100_peek(base:int)->bytes:
    b=bytearray(bytes.fromhex('8a460a53515288c230e4'))  # raw -> DL, preserve regs
    _emit_map_pending_body(b,base,consume=False)
    b.extend(bytes.fromhex('5a595bc3'))
    return bytes(b)


def _build_seg100_consume(base:int)->bytes:
    b=bytearray(bytes.fromhex('8a460e53515288c230e4'))  # draw raw arg is [bp+0e]
    _emit_map_pending_body(b,base,consume=True)
    b.extend(bytes.fromhex('5a595bc3'))
    return bytes(b)


def _build_seg100_safe_helpers(base:int)->tuple[bytes,dict[str,int]]:
    peek_off=base
    peek=_build_seg100_peek(peek_off)
    consume_off=base+len(peek)
    consume=_build_seg100_consume(consume_off)
    return peek+consume, {'peek':peek_off,'consume':consume_off}

# FMV subtitle-path helper.  [BP-0x50] already contains the stock-canonical
# TXT basename (for example 01A.TXT); [BP-0xA0] is the stock CD/ISO TXT path
# later mutated to AVI.  Because AVI and translated TXT intentionally live on
# different drives/trees, do not rely on DOS current-directory resolution.
# Read the fully-qualified CRUSADER.EXE path from the PSP environment, build
# <exe-dir>\FLICS\<canonical basename> in [BP-0x50], verify it by a DOS
# read-only open/close, and only then give it to the stock subtitle constructor.
# On failure return untouched [BP-0xA0], so path problems fall back to original
# CD/ISO subtitles rather than silently disabling the movie subtitle object.
SEG143_LOCAL_SUB_HELPER = bytes.fromhex(
    '1e065356575152161f16078d76b08dbe10ffacaa84c075fab80062cd218ec326a12c0085c00f8493008ec031ff26803d00750726807d010074094781ff00ff72eceb7983c70489fe8cc08ed816078d7eb039ef7367acaa84c075f64f8d5eb039df76594f26803d5c740626803d2f75ef4789e829f883f814724226c605464726c6054c4726c605494726c605434726c605534726c6055c47161f8db610ffacaa84c075fa161f8d56b0b8003dcd21720c89c3b8003ecd218d46b0eb048d8660ff5a595f5e5b071fc3')

# Stock segment144 accepts a payload line beginning with '.'.  Korean local
# subtitle lines therefore carry the two-byte ASCII sentinel '.~' so the stock
# parser itself can remain completely untouched.  The record keeps that pointer
# until draw time; this helper strips exactly '.~' from movie+F6 before the
# normal NULL test / draw.  It then reproduces the overwritten stock LES BX,[BP+6].
# No far call, relocation, stack frame, or persistent state is introduced.
def _build_seg143_sentinel_skip_helper()->bytes:
    # Compact equivalent of the v0.10.31 helper.  LES loads movie+F6:F8 in one
    # instruction, saving enough bytes in segment143's fixed sector gap for the
    # overlay-only font selector without moving any existing relocation. DI is
    # preserved because the overwritten stock instruction touched only ES:BX.
    b=bytearray(bytes.fromhex(
        '57'              # push di
        'c45e06'          # les bx,[bp+6] movie
        '26c4bff600'      # les di,es:[bx+00f6] text pointer
        '8cc0'            # mov ax,es
        '09f8'            # or ax,di
        '7400'            # jz done (patched below)
        '26813d2e7e'      # cmp word es:[di],7e2e ('.~')
        '7500'            # jne done
        '83c702'          # add di,2
        'c45e06'          # les bx,[bp+6] movie
        '2689bff600'      # mov es:[bx+00f6],di
    ))
    done=len(b)
    b.extend(bytes.fromhex('5fc45e06c3')) # pop di; restore stock LES BX,[BP+6]; ret
    # Patch the two short branches by locating their zero-displacement bytes.
    # jz opcode starts at 13, jne at 20 after the leading push di.
    b[14]=(done-15)&0xff
    b[21]=(done-22)&0xff
    return bytes(b)

SEG143_SENTINEL_SKIP_HELPER = _build_seg143_sentinel_skip_helper()

# 143:4060 is a distinct large-movie constructor.  It uniquely writes
# movie+0109h = 00300000h before common initialization.  Keep the normal
# 10x10 MonaS10 object4 for full-screen/timed movies, while the exact 4060
# marker keeps selecting object18. v0.10.52 makes object18 byte-identical to the patched
# MonaS10 10x10 object4 while retaining the stock-empty FONTS.FLX slot, so no existing UI font is repurposed.  EAX returns the
# packed CAFont constructor argument (font index in the high word).
def _build_seg143_overlay_font_select()->bytes:
    # ES:BX is the movie object at 143:34E0.  143:4060 uniquely sets the high
    # word at +010Bh to 0030h as part of movie+0109h=00300000h. Return only a
    # 16-bit font index; the caller pushes index then zero to reproduce the
    # original packed dword CAFont argument in exactly six bytes.
    return bytes.fromhex(
        'b80400'              # mov ax,4
        '2683bf0b0130'        # cmp word es:[bx+010b],0030h
        '7502'                # jne done
        'b012'                # mov al,18 (AH is already zero)
        'c3'                  # ret
    )

# FMV record width is computed DBCS-safely in segment144.  Keep the stock
# segment143 centering formula (600 - record_width) / 2; no extra FMV center
# helper is required.

def _build_seg144_dbc_width_inline()->bytes:
    """DBCS-safe replacement for stock 144:02EC..0356 subtitle width precompute.

    Preserve the stock NULL-text guard, then count the NUL-terminated subtitle
    as logical characters without calling CAFont one raw byte at a time.  Valid
    custom 0x80..0x85 Korean pairs count as one glyph; other bytes count as one.
    Ignore the local '.~' parser sentinel. Object4 and the 143:4060 opening object18 both use MonaS10 10x10 with stock spacing +1 (11px logical advance). The stock segment143 centering formula is retained. The patch is exactly 0x6B bytes and
    adds no relocation or call.
    """
    b=bytearray(); labels={}; fix=[]
    def mark(name): labels[name]=len(b)
    def j8(op,name): b.extend((op,0)); fix.append((len(b)-1,name))

    b.extend(bytes.fromhex('31c9'))            # xor cx,cx
    b.extend(bytes.fromhex('268b4420'))        # mov ax,es:[si+20]
    b.extend(bytes.fromhex('260b4422'))        # or ax,es:[si+22]
    j8(0x74,'done')                             # NULL text -> width 0
    b.extend(bytes.fromhex('26c47c20'))        # les di,es:[si+20]
    # Local Korean FMV lines are prefixed with '.~' solely to satisfy the stock
    # SBCS classifier.  Exclude that marker from rendered width.
    b.extend(bytes.fromhex('26813d2e7e'))       # cmp word es:[di],0x7e2e
    j8(0x75,'loop')                             # jne loop
    b.extend(bytes.fromhex('83c702'))           # add di,2
    mark('loop')
    b.extend(bytes.fromhex('268a05'))           # mov al,es:[di]
    b.extend(bytes.fromhex('08c0')); j8(0x74,'done')
    b.extend(bytes.fromhex('4147'))             # inc cx / inc di
    b.extend(bytes.fromhex('3c80')); j8(0x72,'loop')
    b.extend(bytes.fromhex('3c85')); j8(0x77,'loop')
    b.extend(bytes.fromhex('268a25'))           # mov ah,es:[di]
    b.extend(bytes.fromhex('80fc80')); j8(0x72,'loop')
    b.extend(bytes.fromhex('3c85')); j8(0x72,'pair')
    b.extend(bytes.fromhex('80fce6')); j8(0x77,'loop')
    mark('pair')
    b.extend(bytes.fromhex('47')); j8(0xeb,'loop')
    mark('done')
    # Normal/timed/mission FMV object4 and opening object18 both use MonaS10
    # 10x10: 10px frame + stock +1 x-spacing = 11px.
    b.extend(bytes.fromhex('ba0b00'))            # dx=11 default
    b.extend(bytes.fromhex('c45e0a'))            # les bx,[bp+0a] font object
    b.extend(bytes.fromhex('26837f0a12'))        # cmp word es:[bx+0a],18
    j8(0x75,'width_ready')                        # jne width_ready
    b.extend(bytes.fromhex('ba0b00'))            # object18 dx=11
    mark('width_ready')
    b.extend(bytes.fromhex('89c8f7e2'))          # ax=cx; mul dx
    b.extend(bytes.fromhex('8e4608'))            # restore record object ES
    b.extend(bytes.fromhex('26894424'))          # width low
    b.extend(bytes.fromhex('26895426'))          # width high
    for pos,name in fix:
        rel=labels[name]-(pos+1)
        if not -128<=rel<=127: raise ValueError((name,rel))
        b[pos]=rel & 0xff
    if len(b)>0x6b: raise ValueError(f'FMV inline width patch too large: {len(b)}')
    b.extend(b'\x90'*(0x6b-len(b)))
    return bytes(b)


def _build_seg117_reset_gate(wrapper_off:int)->bytes:
    """Reproduce stock terminal grid reset and clear terminal/CAFont DBCS state."""
    b=bytearray(bytes.fromhex(
        '26c747460000'      # mov word es:[bx+46],0
        '26c747480000'      # mov word es:[bx+48],0
        'c606108e00'        # generic STATE_PENDING=0
        'c606118e00'        # exact expected trail=0
        'c606168e00'        # terminal scan lead=0
        'c606178e00'        # terminal draw lead=0
    ))
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x4a1))
    return bytes(b)


def _build_seg117_scan_gate(wrapper_off:int)->bytes:
    """Recognize only complete valid Korean pairs in the terminal byte stream.

    Unlike the older gate, a single stock 0x80..0xFF glyph is never assumed to
    be a DBCS lead.  The current and next raw bytes are validated together.
    A valid lead consumes only the byte index; its trail is drawn on the next
    iteration and occupies the one terminal column.
    """
    b=bytearray()
    b.extend(b'\x50')                         # push ax
    b.extend(bytes.fromhex('c606178e00'))      # no per-draw lead by default
    b.extend(bytes.fromhex('c45e06'))          # les bx,[bp+6]
    b.extend(bytes.fromhex('26c45f34'))        # les bx,es:[bx+34]
    b.extend(bytes.fromhex('03de'))            # add bx,si
    b.extend(bytes.fromhex('268a07'))          # al=current raw byte
    b.extend(bytes.fromhex('803e168e00'))      # pending terminal scan lead?
    j_trail=len(b); b.extend(b'\x75\x00')
    # No scan lead: validate current+next as one custom Korean pair.
    b.extend(bytes.fromhex('2c80'))             # normalized lead 0..5
    b.extend(bytes.fromhex('3c05'))
    j_single1=len(b); b.extend(b'\x77\x00')
    b.extend(bytes.fromhex('26807f0180'))       # next >= 80h
    j_single2=len(b); b.extend(b'\x72\x00')
    b.extend(bytes.fromhex('3c05'))
    j_lead=len(b); b.extend(b'\x75\x00')       # leads 80..84 are valid
    b.extend(bytes.fromhex('26807f01e6'))       # lead 85 trail <= E6h
    j_single3=len(b); b.extend(b'\x77\x00')
    lead=wrapper_off+len(b)
    b.extend(bytes.fromhex('0480'))             # restore raw lead
    b.extend(bytes.fromhex('a2168e'))           # STATE_TERM_SCAN=lead
    b.extend(bytes.fromhex('268a4701'))         # al=validated trail
    b.extend(bytes.fromhex('a2118e'))           # exact expected trail
    b.extend(b'\x58')                          # pop ax
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x749))
    # The lead was validated on the previous iteration; current is its trail.
    trail=wrapper_off+len(b)
    b.extend(bytes.fromhex('a0168e'))
    b.extend(bytes.fromhex('a2178e'))           # STATE_TERM_DRAW=lead
    b.extend(bytes.fromhex('c606168e00'))
    b.extend(b'\x58')
    b.extend(bytes.fromhex('c45e06'))           # reproduce stock les bx,[bp+6]
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x4bd))
    # Ordinary ASCII/control or a stock single-byte high glyph.
    single=wrapper_off+len(b)
    b.extend(bytes.fromhex('c606168e00'))
    b.extend(bytes.fromhex('c606118e00'))       # ordinary single byte: no expected trail
    b.extend(b'\x58')
    b.extend(bytes.fromhex('c45e06'))
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x4bd))
    _patch_short(b,j_trail,trail,wrapper_off)
    for pos in (j_single1,j_single2,j_single3): _patch_short(b,pos,single,wrapper_off)
    _patch_short(b,j_lead,lead,wrapper_off)
    return bytes(b)


def _build_seg117_draw_gate(wrapper_off:int)->bytes:
    """Prime CAFont for a validated terminal trail before bbox lookups."""
    b=bytearray(b'\x50')
    b.extend(bytes.fromhex('a0178e'))           # al=STATE_TERM_DRAW
    b.extend(bytes.fromhex('84c0'))
    j_single=len(b); b.extend(b'\x74\x00')
    b.extend(bytes.fromhex('a2108e'))           # STATE_PENDING=lead
    b.extend(bytes.fromhex('c606178e00'))       # consume terminal draw marker
    j_done=len(b); b.extend(b'\xeb\x00')
    single=wrapper_off+len(b)
    b.extend(bytes.fromhex('c606108e00'))       # stock single byte: no DBCS
    b.extend(bytes.fromhex('c606118e00'))       # no expected trail
    done=wrapper_off+len(b)
    b.extend(b'\x58')
    b.extend(bytes.fromhex('c45e06'))           # reproduce stock les bx,[bp+6]
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x61e))
    _patch_short(b,j_single,single,wrapper_off)
    _patch_short(b,j_done,done,wrapper_off)
    return bytes(b)


def _build_seg117_final_draw_gate(wrapper_off:int)->bytes:
    """Prime the <MORE> path at the common 0703 single-character draw merge.

    Normal terminal rendering has already passed 061B, so STATE_PENDING must be
    preserved there.  <MORE> bypasses 061B and leaves STATE_TERM_DRAW set; only
    in that case is the validated lead copied into STATE_PENDING here.
    """
    b=bytearray(bytes.fromhex('268a1f'))        # stock mov bl,es:[bx]
    b.extend(b'\x50')
    b.extend(bytes.fromhex('a0178e'))
    b.extend(bytes.fromhex('84c0'))
    j_done=len(b); b.extend(b'\x74\x00')
    b.extend(bytes.fromhex('a2108e'))
    b.extend(bytes.fromhex('c606178e00'))
    done=wrapper_off+len(b)
    b.extend(b'\x58')
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x706))
    _patch_short(b,j_done,done,wrapper_off)
    return bytes(b)


def _enc_len(text:str)->int:
    return sum(1 if ord(ch)<128 else 2 for ch in text)


TERMINAL_USECODE_CLASSES={2585,2591,2593}

def _runtime_context_char_sets(base_dir:Path)->dict[str,set[str]]:
    """Return runtime glyph sets grouped by the renderer that can consume them.

    The terminal classes are the only USECODE classes routed through the dedicated
    object6 terminal renderer.  Keeping this split explicit lets small/large general
    CAFont objects stop before terminal-only DBCS frames instead of carrying hundreds
    of unreachable placeholder directory entries.
    """
    exe=_catalog_char_set(base_dir,'exe_items_ui_ko.csv')
    pickup=_catalog_char_set(
        base_dir,'exe_items_ui_ko.csv',
        lambda e: (0xE6811<=int(e.get('offset',0))<=0xE6939) or int(e.get('offset',0)) in (0xE70A4,0xE70AC))
    terminal=_catalog_char_set(
        base_dir,'usecode_ko.csv',
        lambda e: int(e.get('class',-1)) in TERMINAL_USECODE_CLASSES)
    general_usecode=_catalog_char_set(
        base_dir,'usecode_ko.csv',
        lambda e: int(e.get('class',-1)) not in TERMINAL_USECODE_CLASSES)
    general=general_usecode|exe
    non_fmv=general|terminal
    fmv=_catalog_char_set(base_dir,'fmv_ko.csv')
    return {
        'exe':exe, 'pickup':pickup, 'terminal':terminal,
        'general':general, 'non_fmv':non_fmv, 'fmv':fmv,
    }

def build_charset(base_dir:Path)->tuple[list[str],dict[str,bytes]]:
    """Build a deterministic context-ordered dense custom DBCS.

    The byte mapping remains one dense 743-frame namespace.  Only the ordering is
    chosen so renderers with smaller reachable character sets occupy a contiguous
    prefix and can use a shorter, stock-valid frame directory.
    """
    ctx=_runtime_context_char_sets(Path(base_dir))
    pickup=ctx['pickup']; general=ctx['general']; terminal=ctx['terminal']
    non_fmv=ctx['non_fmv']; fmv=ctx['fmv']
    groups=(pickup, general-pickup, terminal-general, fmv-non_fmv)
    ordered=[]
    seen=set()
    for group in groups:
        for ch in sorted(group,key=ord):
            if ch not in seen:
                seen.add(ch); ordered.append(ch)
    all_chars=non_fmv|fmv
    if seen!=all_chars:
        raise ValueError('context-ordered DBCS map did not cover every translated character')
    if len(ordered)>743:
        raise ValueError(f'custom DBCS character set overflow: {len(ordered)}>743 (frames 257..999)')
    mapping={}
    for i,ch in enumerate(ordered):
        mapping[ch]=bytes((0x80+(i//128),0x80+(i%128)))
    return ordered,mapping


def encode_text(text:str,mapping:dict[str,bytes])->bytes:
    out=bytearray()
    for ch in text:
        o=ord(ch)
        if o<0x80:
            out.append(o)
        else:
            try: out.extend(mapping[ch])
            except KeyError as e: raise ValueError(f'character not in DBCS map: {ch!r}') from e
    return bytes(out)


def _near_call(src:int,target:int)->bytes:
    # E8 displacement is relative to the instruction immediately after CALL.
    d=(target-(src+3)) & 0xffff
    return b'\xe8'+struct.pack('<H',d)


def _near_jmp(src:int,target:int)->bytes:
    # E9 displacement is relative to the instruction immediately after JMP.
    d=(target-(src+3)) & 0xffff
    return b'\xe9'+struct.pack('<H',d)


def _append_generic_state_reset(b:bytearray)->None:
    """Clear generic DBCS state. Terminal scan/draw state is independent."""
    b.extend(bytes.fromhex('c606108e00'))      # STATE_PENDING=0
    b.extend(bytes.fromhex('c606118e00'))      # expected trail=0


def _build_seg51_pickup_width_helper()->bytes:
    """Measure the pickup item name without entering the shared DBCS renderer.

    Segment 51 calls the generic CAFont measurement path synchronously while an
    item is being transferred into the avatar inventory.  That call is the one
    pickup-time path where a DBCS scanner can run before the item-use process
    returns control to the actor.  Keep it completely state-free here.

    The helper receives one far pointer (the encoded item name) below a *near*
    return address and returns the object13 CAFont advance in AX.  Korean pairs
    are 10px.  ASCII advances reproduce every character currently present in
    the pickup catalogue; unknown single-byte characters conservatively use
    the stock Galmuri9/CAFont common advance of 6px.
    """
    b=bytearray()
    b.extend(bytes.fromhex(
        '558bec'          # push bp; mov bp,sp
        '53515206'        # preserve bx,cx,dx,es
        'c45e04'          # les bx,[bp+4]  (far item-name pointer)
        '33c0'            # xor ax,ax      (width)
    ))
    loop=len(b)
    b.extend(bytes.fromhex('268a17'))            # mov dl,es:[bx]
    b.extend(bytes.fromhex('84d2'))              # test dl,dl
    j_done=len(b); b.extend(b'\x74\x00')      # jz done
    b.extend(bytes.fromhex('80fa80'))            # cmp dl,80h
    j_ascii=len(b); b.extend(b'\x72\x00')     # jb ascii
    # Complete custom pair? 80..84/80..ff or 85/80..e6.
    b.extend(bytes.fromhex('80fa85'))            # cmp dl,85h
    j_single1=len(b); b.extend(b'\x77\x00')   # ja single
    b.extend(bytes.fromhex('26807f0180'))        # next >= 80h
    j_single2=len(b); b.extend(b'\x72\x00')   # jb single
    b.extend(bytes.fromhex('80fa85'))            # lead == 85?
    j_pair=len(b); b.extend(b'\x75\x00')      # jne pair
    b.extend(bytes.fromhex('26807f01e6'))        # 85 trail <= e6
    j_single3=len(b); b.extend(b'\x77\x00')   # ja single
    pair=len(b)
    b.extend(bytes.fromhex('83c00a83c302'))      # width +=10; ptr +=2
    j_loop1=len(b); b.extend(b'\xeb\x00')     # loop
    # ASCII widths used by the current pickup catalogue.  Default advance 6.
    ascii_pos=len(b)
    b.extend(bytes.fromhex('b90600'))            # mov cx,6
    b.extend(bytes.fromhex('80fa20'))            # space
    j_not_space=len(b); b.extend(b'\x75\x00')
    b.extend(bytes.fromhex('b90300'))            # width=3
    j_add1=len(b); b.extend(b'\xeb\x00')
    not_space=len(b)
    b.extend(bytes.fromhex('80fa2d'))            # '-'
    j_not_hyphen=len(b); b.extend(b'\x75\x00')
    b.extend(bytes.fromhex('b90400'))            # width=4
    j_add2=len(b); b.extend(b'\xeb\x00')
    not_hyphen=len(b)
    b.extend(bytes.fromhex('80fa31'))            # '1'
    j_not_one=len(b); b.extend(b'\x75\x00')
    b.extend(bytes.fromhex('b90300'))            # width=3
    j_add3=len(b); b.extend(b'\xeb\x00')
    not_one=len(b)
    b.extend(bytes.fromhex('80fa34'))            # '4'
    j_not_four=len(b); b.extend(b'\x75\x00')
    b.extend(bytes.fromhex('b90700'))            # width=7
    j_add4=len(b); b.extend(b'\xeb\x00')
    not_four=len(b)
    b.extend(bytes.fromhex('80fa4c'))            # 'L'
    j_not_l=len(b); b.extend(b'\x75\x00')
    b.extend(bytes.fromhex('b90500'))            # width=5
    j_add5=len(b); b.extend(b'\xeb\x00')
    not_l=len(b)
    b.extend(bytes.fromhex('80fa4d'))            # 'M'
    j_add=len(b); b.extend(b'\x75\x00')      # default 6
    b.extend(bytes.fromhex('b90a00'))            # 'M' width=10
    add=len(b)
    b.extend(bytes.fromhex('01c883c301'))        # add ax,cx; inc bx
    j_loop2=len(b); b.extend(b'\xeb\x00')
    # Non-Korean high byte: one conservative stock single-byte advance.
    single=len(b)
    b.extend(bytes.fromhex('83c00643'))          # width +=6; inc bx
    j_loop3=len(b); b.extend(b'\xeb\x00')
    done=len(b)
    b.extend(bytes.fromhex('075a595b5dc3'))      # pop es,dx,cx,bx,bp; ret

    def br(pos,target):
        disp=target-(pos+2)
        if not -128 <= disp <= 127:
            raise ValueError('seg51 pickup helper short branch out of range')
        b[pos+1]=disp & 0xff
    br(j_done,done); br(j_ascii,ascii_pos)
    for pos in (j_single1,j_single2,j_single3): br(pos,single)
    br(j_pair,pair)
    for pos in (j_loop1,j_loop2,j_loop3): br(pos,loop)
    br(j_not_space,not_space); br(j_not_hyphen,not_hyphen)
    br(j_not_one,not_one); br(j_not_four,not_four); br(j_not_l,not_l)
    for pos in (j_add1,j_add2,j_add3,j_add4,j_add5): br(pos,add)
    br(j_add,add)
    return bytes(b)


def _build_seg51_full_slots_retry(wrapper_off:int)->bytes:
    """Break a permanently saturated pickup pool without re-entering cleanup.

    This runs only on the stock all-eight-slots-full return path.  Mark slot 0
    to expire on the next normal frame update, then execute the original
    epilogue.  No resource is freed synchronously from inside item transfer.
    """
    return bytes.fromhex('c706bc8301005f5ec9cb')


def _build_seg89_reset_subroutine()->bytes:
    b=bytearray(); _append_generic_state_reset(b); b.extend(b'\xc3')
    return bytes(b)


def _build_seg89_entry_reset_gate(wrapper_off:int, reset_off:int, stock_body:int)->bytes:
    """Reproduce function prologue, clear pending DBCS lead, resume stock."""
    b=bytearray(bytes.fromhex('558bec'))
    c=wrapper_off+len(b); b.extend(_near_call(c,reset_off))
    j=wrapper_off+len(b); b.extend(_near_jmp(j,stock_body))
    return bytes(b)


def _build_seg89_pair_validator(base:int)->bytes:
    """Validate ES:BX as one custom Korean pair; return CF=1 and prime lead.

    The validator always clears stale pending state first.  A pair is valid
    only for leads 80..84 with trails 80..FF, or lead 85 with trails 80..E6.
    It never interprets a single stock high-byte glyph as DBCS by itself.
    """
    b=bytearray(bytes.fromhex('c606108e00c606118e00'))  # clear stale pair state
    b.extend(bytes.fromhex('268a07'))             # al=es:[bx]
    b.extend(bytes.fromhex('2c80'))               # normalize lead
    b.extend(bytes.fromhex('3c05'))               # 0..5 only
    j_bad1=len(b); b.extend(b'\x77\x00')
    b.extend(bytes.fromhex('26807f0180'))         # next >= 80h
    j_bad2=len(b); b.extend(b'\x72\x00')
    b.extend(bytes.fromhex('3c05'))
    j_valid=len(b); b.extend(b'\x75\x00')        # leads 80..84
    b.extend(bytes.fromhex('26807f01e6'))         # lead 85: next <= E6
    j_bad3=len(b); b.extend(b'\x77\x00')
    valid=base+len(b)
    b.extend(bytes.fromhex('0480'))               # restore raw lead
    b.extend(bytes.fromhex('a2108e'))             # STATE_PENDING=lead
    b.extend(bytes.fromhex('268a4701'))           # al=validated trail
    b.extend(bytes.fromhex('a2118e'))             # STATE_FRAME=exact trail
    b.extend(bytes.fromhex('f9c3'))               # stc; ret
    bad=base+len(b)
    b.extend(bytes.fromhex('f8c3'))               # clc; ret
    for pos in (j_bad1,j_bad2,j_bad3): _patch_short(b,pos,bad,base)
    _patch_short(b,j_valid,valid,base)
    return bytes(b)


def _build_seg89_pair_gate_15c(wrapper_off:int,validator_off:int)->bytes:
    """Atomically turn [bp+0a] Korean lead+trail into one draw iteration."""
    b=bytearray(bytes.fromhex('c45e0a'))
    c=wrapper_off+len(b); b.extend(_near_call(c,validator_off))
    jnc=len(b); b.extend(b'\x73\x00')
    b.extend(bytes.fromhex('ff460a'))             # pointer -> trail
    no=wrapper_off+len(b)
    b.extend(bytes.fromhex('c45e0a'))             # stock expects ES:BX current
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x164))
    _patch_short(b,jnc,no,wrapper_off)
    return bytes(b)


def _build_seg89_pair_gate_183(wrapper_off:int,validator_off:int)->bytes:
    """Prime a pair before the clipped-draw metrics precheck."""
    b=bytearray(bytes.fromhex('c45e0c'))
    c=wrapper_off+len(b); b.extend(_near_call(c,validator_off))
    jnc=len(b); b.extend(b'\x73\x00')
    b.extend(bytes.fromhex('ff460c'))             # pointer -> trail
    no=wrapper_off+len(b)
    # Reproduce overwritten stock 19C..19F and continue at 1A0.
    b.extend(bytes.fromhex('168d46fa'))           # push ss; lea ax,[bp-6]
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x1a0))
    _patch_short(b,jnc,no,wrapper_off)
    return bytes(b)


def _build_seg89_pair_gate_1f9(wrapper_off:int,validator_off:int)->bytes:
    """Prime a pair before the width/height measurement loop."""
    b=bytearray(bytes.fromhex('c45e0a'))
    c=wrapper_off+len(b); b.extend(_near_call(c,validator_off))
    jnc=len(b); b.extend(b'\x73\x00')
    b.extend(bytes.fromhex('ff460a'))             # pointer -> trail
    no=wrapper_off+len(b)
    # Reproduce overwritten stock 211..214 and continue at 215.
    b.extend(bytes.fromhex('168d46fc'))           # push ss; lea ax,[bp-4]
    j=wrapper_off+len(b); b.extend(_near_jmp(j,0x215))
    _patch_short(b,jnc,no,wrapper_off)
    return bytes(b)


def _build_seg89_clip_cleanup(wrapper_off:int,reset_off:int)->bytes:
    """Clipped 0183 exit: discard an unconsumed pending pair and return."""
    b=bytearray(); c=wrapper_off+len(b); b.extend(_near_call(c,reset_off))
    b.extend(bytes.fromhex('89f05f5ec9cb'))       # ax=si; pop di/si; leave; retf
    return bytes(b)


def _build_seg89_measure_cleanup(wrapper_off:int,reset_off:int)->bytes:
    """01F9 normal exit: measurement must not leak a pending lead."""
    b=bytearray(); c=wrapper_off+len(b); b.extend(_near_call(c,reset_off))
    b.extend(bytes.fromhex('5f5ec9cb'))           # pop di/si; leave; retf
    return bytes(b)


def _parse_ne(data:bytearray):
    ne=struct.unpack_from('<I',data,0x3c)[0]
    if data[ne:ne+2]!=b'NE': raise ValueError('not NE executable')
    segcnt=struct.unpack_from('<H',data,ne+0x1c)[0]
    segtab=ne+struct.unpack_from('<H',data,ne+0x22)[0]
    shift=struct.unpack_from('<H',data,ne+0x32)[0]
    return ne,segtab,shift,segcnt


def _seg_info(data:bytearray, segno:int):
    _,st,shift,count=_parse_ne(data)
    if not 1<=segno<=count: raise ValueError('bad segment')
    q=st+(segno-1)*8
    sector,length,flags,minalloc=struct.unpack_from('<HHHH',data,q)
    length=length or 0x10000
    off=sector<<shift
    if segno<count:
        nsector=struct.unpack_from('<H',data,q+8)[0]
        nextoff=nsector<<shift
    else:
        nextoff=len(data)
    return q,off,length,flags,minalloc,nextoff



def _internal_reloc_target(data:bytearray, segno:int, source_offset:int)->tuple[int,int,int,int]:
    q,off,length,flags,minalloc,nextoff=_seg_info(data,segno)
    if not (flags & 0x0100): raise ValueError(f'segment {segno} has no relocation table')
    rp=off+length; n=struct.unpack_from('<H',data,rp)[0]
    for i in range(n):
        st,fl,src,t1,t2=struct.unpack_from('<BBHHH',data,rp+2+8*i)
        if src==source_offset:
            return st,fl,t1,t2
    raise ValueError(f'missing relocation at {segno}:{source_offset:04x}')


def _extend_segment_with_internal_relocs(data:bytearray, segno:int, payload:bytes, *,
                                         retarget:dict[int,tuple[int,int]]|None=None,
                                         add:list[tuple[int,int,int]]|None=None)->int:
    """Extend/rewrite an NE segment while preserving exact internal relocation semantics."""
    retarget=retarget or {}; add=add or []
    q,off,oldlen,flags,minalloc,nextoff=_seg_info(data,segno)
    if not (flags & 0x0100): raise ValueError(f'segment {segno} has no relocation table')
    oldrp=off+oldlen
    nrel=struct.unpack_from('<H',data,oldrp)[0]
    records=[list(struct.unpack_from('<BBHHH',data,oldrp+2+8*i)) for i in range(nrel)]
    seen=set()
    for r in records:
        st,fl,src,t1,t2=r
        if src in retarget:
            if (st,fl)!=(0x03,0x00):
                raise ValueError(f'unexpected relocation kind at {segno}:{src:04x}: {st:02x}/{fl:02x}')
            nt1,nt2=retarget[src]; r[3]=nt1; r[4]=nt2; seen.add(src)
    missing=set(retarget)-seen
    if missing: raise ValueError(f'missing relocation sources in segment {segno}: {sorted(missing)}')
    for src,t1,t2 in add:
        if any(r[2]==src for r in records):
            raise ValueError(f'duplicate relocation source {segno}:{src:04x}')
        records.append([0x03,0x00,src,t1,t2])
    newlen=oldlen+len(payload); newrp=off+newlen
    if newlen>0x10000: raise ValueError(f'NE segment {segno} exceeds 64KiB')
    if any(not 0<=src<newlen for src,_,_ in add):
        raise ValueError(f'NE segment {segno} new relocation source out of range')
    rbytes=2+8*len(records)
    if newrp+rbytes>nextoff:
        raise ValueError(f'NE segment {segno} extension/relocations exceed sector gap')
    # payload begins at the old relocation table; the rewritten relocation table follows it.
    data[oldrp:newrp]=payload
    struct.pack_into('<H',data,newrp,len(records))
    for i,r in enumerate(records):
        struct.pack_into('<BBHHH',data,newrp+2+8*i,*r)
    struct.pack_into('<H',data,q+2,newlen if newlen<0x10000 else 0)
    if minalloc==oldlen:
        struct.pack_into('<H',data,q+6,newlen if newlen<0x10000 else 0)
    return oldlen



def _build_seg15_obj4_evict_helper(base:int)->tuple[bytes,int]:
    """Evict the cached FONTS object4 using Crusader's stock cache-free API.

    The successful cold event and failing briefing->event sequence differ at
    the resource-cache state: after a briefing, object4 can already be resident
    and 15:0159 takes its cache-HIT/LRU-touch branch.  This diagnostic helper
    removes only that one cached object immediately before the confirmed
    22:3A75 -> 143:3F77 event so that event sees the same cache-MISS/load state
    as the successful cold event.

    It does not prefetch a frame and never keeps a returned frame pointer.  The
    cache entry is released through stock 14:091A, which is the engine's normal
    cached-allocation release path and clears the corresponding DS:0D8C slot.
    """
    b=bytearray()
    b.extend(bytes.fromhex('9c601e06'))                  # pushf; pusha; push ds; push es
    b.extend(bytes.fromhex('a1e8480b06ea48'))            # FONTS far ptr ready?
    jz_fonts=len(b); b.extend(b'\x74\x00')
    b.extend(bytes.fromhex('c41ee848'))                  # les bx,[48e8] FONTS handle
    b.extend(bytes.fromhex('be0400'))                    # si = object4
    b.extend(bytes.fromhex('26037704'))                  # si += es:[bx+4] archive base
    b.extend(bytes.fromhex('8bc6c1e002'))                # ax=si; ax*=4
    b.extend(bytes.fromhex('c41e8c0d03d8'))              # les bx,[0d8c]; bx+=ax
    b.extend(bytes.fromhex('66268b07'))                  # eax = cached data pointer
    b.extend(bytes.fromhex('6685c0'))                    # test eax,eax
    jz_empty=len(b); b.extend(b'\x74\x00')
    b.extend(bytes.fromhex('6650'))                      # push dword cache data ptr
    call_opcode=len(b); b.extend(bytes.fromhex('9affff0000'))  # -> 14:091A
    b.extend(bytes.fromhex('83c404'))                    # add sp,4
    done=len(b)
    for pos in (jz_fonts,jz_empty):
        disp=done-(pos+2)
        if not -128<=disp<=127: raise ValueError('obj4 evict branch out of range')
        b[pos+1]=disp & 0xff
    b.extend(bytes.fromhex('071f619dcb'))                # pop es; pop ds; popa; popf; retf
    return bytes(b), base+call_opcode+1


def _build_seg15_obj18_evict_helper(base:int)->tuple[bytes,int]:
    """Conservative object18 MISS for the separate 22:3A94 / 143:4060 path.

    Mirrors the stock allocator's already field-tested object4 removal.
    Scope: one constructor entrypoint, not the shared CAFont or global LRU.
    This still requires actual Weasel / mission-video runtime validation.
    """
    payload, free_src = _build_seg15_obj4_evict_helper(base)
    search = bytes.fromhex('be0400')  # mov si, object4
    at=payload.find(search)
    if at<0 or payload.count(search)!=1:
        raise ValueError('object18 cache helper unexpected layout')
    payload=payload[:at]+bytes.fromhex('be1200')+payload[at+3:]
    return payload, free_src


def _build_seg22_obj18_force_miss_wrapper(base:int)->tuple[bytes,int,int]:
    """One-call object18 eviction followed by an unchanged 143:4060 tail-jump."""
    return _build_seg22_obj4_force_miss_wrapper(base)


def _build_seg22_obj4_force_miss_wrapper(base:int)->tuple[bytes,int,int]:
    """Call the object4 eviction helper, then tail-jump to stock 143:3F77."""
    b=bytearray()
    call_opcode=len(b); b.extend(bytes.fromhex('9affff0000'))  # -> seg15 helper
    jmp_opcode=len(b); b.extend(bytes.fromhex('eaffff0000'))   # -> 143:3F77
    return bytes(b), base+call_opcode+1, base+jmp_opcode+1


def _extend_segment(data:bytearray, segno:int, payload:bytes)->int:
    """Append bytes inside an existing NE sector gap and move relocations."""
    q,off,oldlen,flags,minalloc,nextoff=_seg_info(data,segno)
    if not (flags & 0x0100): raise ValueError(f'segment {segno} has no relocation table')
    oldrp=off+oldlen
    nrel=struct.unpack_from('<H',data,oldrp)[0]
    rbytes=2+8*nrel
    newlen=oldlen+len(payload)
    if newlen>0x10000: raise ValueError(f'NE segment {segno} exceeds 64KiB')
    newrp=off+newlen
    if newrp+rbytes>nextoff:
        # Digital auto-data ends exactly at EOF, followed by a zero-sector
        # uninitialized segment. Only that verified layout may grow the file.
        _,_,_,count=_parse_ne(data)
        if not (segno==count-1 and nextoff==0 and oldrp+rbytes==len(data)
                and _seg_info(data,count)[1]==0):
            raise ValueError(f'NE segment {segno} extension exceeds sector gap')
    reloc=bytes(data[oldrp:oldrp+rbytes])
    # Move relocation block first because payload begins where the old table was.
    data[newrp:newrp+rbytes]=reloc
    data[oldrp:newrp]=payload
    struct.pack_into('<H',data,q+2,newlen if newlen<0x10000 else 0)
    # These Crusader segments use minalloc == file length. Keep the invariant.
    if minalloc==oldlen:
        struct.pack_into('<H',data,q+6,newlen if newlen<0x10000 else 0)
    return oldlen


def patch_exe_renderer(exe:Path)->dict:
    data=bytearray(exe.read_bytes())
    import hashlib
    digest=hashlib.sha256(data).hexdigest()
    digital=digest=='60dfc1b3deac042e9a177b60a612f3a76828f6206995bcc4740cc7b35ab15636'
    if not digital and digest!='dd0e9eea3547ee0c61a7f016a19978a4222ac37ba2def169c2a216d4231acbe3':
        raise ValueError('unsupported pristine EXE hash')
    # The supplied digital build omits one earlier NE segment. Corresponding
    # patched code segments retain the same sizes and intra-segment offsets.
    def sn(n): return n-1 if digital else n
    state_base=0x8dbc if digital else 0x8e10
    def adapt_payload(payload):
        if not digital: return payload
        # Explicit DS operands in injected code, not a blanket byte rewrite.
        for op in (b'\x8a\x1e', b'\x3a\x16', b'\xc6\x06', b'\x80\x3e', b'\xa0', b'\xa2'):
            for delta in (0,1,6,7):
                old=op+struct.pack('<H',0x8e10+delta)
                new=op+struct.pack('<H',state_base+delta)
                payload=payload.replace(old,new)
        for old,new in (('c706bc83','c7066883'),('a1e8480b06ea48','a196480b069848'),('c41ee848','c41e9648'),('c41e8c0d','c41e3c0d')):
            payload=payload.replace(bytes.fromhex(old),bytes.fromhex(new))
        return payload
    NE_SEG_ITEM=sn(51)
    NE_SEG_FONT_TEXT=sn(100)
    NE_SEG_TEXT_CORE=sn(89)
    NE_SEG_TERMINAL=sn(117)
    NE_SEG_FMV=sn(143)
    NE_SEG_FMV_PARSER=sn(144)
    NE_SEG_DATA=sn(145)
    NE_SEG_RESOURCE_CACHE=sn(15)
    NE_SEG_FMV_CALLERS=sn(22)
    NE_SEG_FMV_CALLERS_ALT=sn(126)
    NE_SEG_FMV_CALLERS_SPECIAL=sn(128)
    # Hard guards against patching a similar but byte-different executable.
    q15,o15,l15,_,_,_=_seg_info(data,NE_SEG_RESOURCE_CACHE)
    q22,o22,l22,_,_,_=_seg_info(data,NE_SEG_FMV_CALLERS)
    q51,o51,l51,_,_,_=_seg_info(data,NE_SEG_ITEM)
    q100,o100,l100,_,_,_=_seg_info(data,NE_SEG_FONT_TEXT)
    q89,o89,l89,_,_,_=_seg_info(data,NE_SEG_TEXT_CORE)
    q117,o117,l117,_,_,_=_seg_info(data,NE_SEG_TERMINAL)
    q126,o126,l126,_,_,_=_seg_info(data,NE_SEG_FMV_CALLERS_ALT)
    q128,o128,l128,_,_,_=_seg_info(data,NE_SEG_FMV_CALLERS_SPECIAL)
    q143,o143,l143,_,_,_=_seg_info(data,NE_SEG_FMV)
    q144,o144,l144,_,_,_=_seg_info(data,NE_SEG_FMV_PARSER)
    q145,o145,l145,_,_,_=_seg_info(data,NE_SEG_DATA)
    if (l15,l22,l51,l100,l89,l117,l126,l128,l143,l144,l145)!=(0x526,0x4486,0x9c8,0x355,0x523,0xaa3,0x1a3e,0x8f6,0x4371,0x6f5,state_base):
        raise ValueError('unexpected Crusader NE segment layout')
    ne,_,_,_=_parse_ne(data)
    if struct.unpack_from('<H',data,ne+0x0e)[0] != NE_SEG_DATA:
        raise ValueError('unexpected NE automatic data segment')
    guards={
        # Full stock FLX frame-fetch used by CAFont.
        o15+0x26a:bytes.fromhex('558bec83ec10ff760a66ff76060ee8defe'),
        # Every stock FAR CALL that targets 143:3F77. The relocation target is
        # checked separately below; here guard the opcode/caller cleanup bytes.
        o22+0x3a4f:bytes.fromhex('9affff000083c410'),
        o22+0x3a74:bytes.fromhex('9affff000083c410'),
        o126+0x0d76:bytes.fromhex('9affff000083c410'),
        o126+0x0d9c:bytes.fromhex('9affff000083c410'),
        o128+0x035b:bytes.fromhex('9affff000083c410'),
        o51+0x634:bytes.fromhex('66ff76d8168d46cc509affff000083c408050f00'),
        o51+0x42e:bytes.fromhex('83bc6883007559' if digital else '83bcbc83007559'),
        o51+0x5a3:bytes.fromhex('0bc27416'),
        o51+0x5bd:bytes.fromhex('8b56e68b46e4'),
        o51+0x702:bytes.fromhex('81fa22847403e944fe' if digital else '81fa76847403e944fe'),
        o51+0x70b:bytes.fromhex('5f5ec9cb'),
        o100+0x40:bytes.fromhex('8a460eb40050'),
        o100+0x89:bytes.fromhex('8a460ab400'),
        o100+0xc2:bytes.fromhex('8a460ab400'),
        o100+0xfb:bytes.fromhex('8a460ab40050'),
        o100+0x12c:bytes.fromhex('c45e0c268907'),
        o100+0x330:bytes.fromhex('558bec'),
        o89+0x71:bytes.fromhex('558bec83ec24'),
        o89+0x15c:bytes.fromhex('558bec'),
        o89+0x161:bytes.fromhex('c45e0a268a07'),
        o89+0x183:bytes.fromhex('558bec83ec06'),
        o89+0x19c:bytes.fromhex('168d46fa'),
        o89+0x1b9:bytes.fromhex('ff5f1c'),
        o89+0x1f3:bytes.fromhex('8bc65f'),
        o89+0x1f9:bytes.fromhex('558bec83ec04'),
        o89+0x211:bytes.fromhex('168d46fc'),
        o89+0x279:bytes.fromhex('5f5ec9cb'),
        o117+0x446:bytes.fromhex('83fe14'),
        o117+0x46c:bytes.fromhex('26803f01740146'),
        o117+0x495:bytes.fromhex('26c74746000026c747480000'),
        o117+0x529:bytes.fromhex('c1e003'),
        o117+0x61b:bytes.fromhex('c45e0626c45f3403de268a07'),
        o117+0x65e:bytes.fromhex('c1e003'),
        o117+0x6e2:bytes.fromhex('c1e003'),
        o117+0x703:bytes.fromhex('268a1f'),
        o117+0x71d:bytes.fromhex('26ff4746'),
        o117+0x724:bytes.fromhex('26837f4614'),
        o117+0x77f:bytes.fromhex('c45e06'),
        o117+0x782:bytes.fromhex('26ff4738'),
        o117+0x797:bytes.fromhex('c1e003'),
        o117+0x81c:bytes.fromhex('c1e003'),
        o143+0x1dcd:bytes.fromhex('666858020f00'),
        o143+0x1e65:bytes.fromhex('66b858020000662b46f866d1e8'),
        o143+0x1ece:bytes.fromhex('666800005802'),
        o143+0x0211:bytes.fromhex('6626c787090100000600'),
        o143+0x31fa:bytes.fromhex('2683bfbe0000741e'),
        o143+0x34e0:bytes.fromhex('666800000400'),
        o143+0x4100:bytes.fromhex('6626c787090100003000'),
        o143+0x3202:bytes.fromhex('168d8660ff50666a00'),
        o143+0x34fd:bytes.fromhex('6626ffb7a8006626ffb7a400'),
        o144+0x0c0:bytes.fromhex('83c4088b56088b46065f5dcb'),
        o144+0x1be:bytes.fromhex('83c404b0015fc9cb'),
        o144+0x421:bytes.fromhex('8e46fe268a0498ba00008bd88ec2268a87256b98a90c00753b' if digital else '8e46fe268a0498ba00008bd88ec2268a87796b98a90c00753b'),
    }
    for pos,want in guards.items():
        if bytes(data[pos:pos+len(want)])!=want:
            raise ValueError(f'EXE code guard mismatch at {pos:#x}')

    # The complete stock set of direct 143:3F77 callers is a hard runtime contract.
    # Missing even one of these was the central defect in v0.10.47.
    expected_3f77={(sn(n),off) for n,off in ((22,0x3a50),(22,0x3a75),(126,0x0d77),(126,0x0d9d),(128,0x035c))}
    for segno,src in sorted(expected_3f77):
        if _internal_reloc_target(data,segno,src)!=(0x03,0x00,NE_SEG_FMV,0x3f77):
            raise ValueError(f'unexpected 143:3F77 relocation at {segno}:{src:04x}')
    # Also prove that there is no sixth direct internal caller hidden elsewhere.
    actual_3f77=set()
    _,_,_,segcnt=_parse_ne(data)
    for segno in range(1,segcnt+1):
        qx,ox,lx,fx,_,_=_seg_info(data,segno)
        if not (fx & 0x0100):
            continue
        rp=ox+lx; nrel=struct.unpack_from('<H',data,rp)[0]
        for i in range(nrel):
            st,fl,src,t1,t2=struct.unpack_from('<BBHHH',data,rp+2+8*i)
            if (st,fl,t1,t2)==(0x03,0x00,NE_SEG_FMV,0x3f77):
                actual_3f77.add((segno,src))
    if actual_3f77!=expected_3f77:
        raise ValueError(f'unexpected complete 143:3F77 caller set: {sorted(actual_3f77)}')

    # Add writable DBCS state to auto-data first. Its offsets are compiled into
    # the helpers above and exactly follow the original 0x8e10 bytes.
    dbase=_extend_segment(data,NE_SEG_DATA,b'\0'*STATE_SIZE)
    if dbase!=state_base: raise ValueError('unexpected DBCS state base')

    # Font/text segment.  High bytes are stock single-byte glyphs unless a
    # string scanner has explicitly primed STATE_PENDING after validating both
    # bytes of one Korean pair.  Metrics only *peek* at the mapped frame; the
    # actual draw consumes the lead exactly once.  There is no persistent frame
    # cache, eliminating cross-string/cache poisoning during long play sessions.
    payload100,offs100=_build_seg100_safe_helpers(l100)
    h100=_extend_segment(data,NE_SEG_FONT_TEXT,adapt_payload(payload100))
    peek_frame=offs100['peek']
    consume_frame=offs100['consume']
    data[o100+0x40:o100+0x46]=_near_call(0x40,consume_frame)+b'\x50\x90\x90'
    data[o100+0x89:o100+0x8e]=_near_call(0x89,peek_frame)+b'\x90\x90'
    data[o100+0xc2:o100+0xc7]=_near_call(0xc2,peek_frame)+b'\x90\x90'
    data[o100+0xfb:o100+0x101]=_near_call(0xfb,peek_frame)+b'\x50\x90\x90'
    # 100:012C and 100:0330 remain stock.  Lead bytes are never drawn as blank
    # characters now, and 100:0330 ultimately calls the patched 89:01F9 loop.

    # Text core.  All three independent string loops validate Korean pairs
    # atomically before CAFont sees a byte: 015C draw, 0183 clipped draw and
    # 01F9 measurement.  This removes byte-by-byte DBCS state accumulation.
    seg89_reset_off=l89
    reset_sub=_build_seg89_reset_subroutine()
    r15_off=seg89_reset_off+len(reset_sub)
    r15=_build_seg89_entry_reset_gate(r15_off,seg89_reset_off,0x15f)
    validator_off=r15_off+len(r15)
    validator=_build_seg89_pair_validator(validator_off)
    gate15_off=validator_off+len(validator)
    gate15=_build_seg89_pair_gate_15c(gate15_off,validator_off)
    r183_off=gate15_off+len(gate15)
    r183=_build_seg89_entry_reset_gate(r183_off,seg89_reset_off,0x186)
    gate183_off=r183_off+len(r183)
    gate183=_build_seg89_pair_gate_183(gate183_off,validator_off)
    r1f9_off=gate183_off+len(gate183)
    r1f9=_build_seg89_entry_reset_gate(r1f9_off,seg89_reset_off,0x1fc)
    gate1f9_off=r1f9_off+len(r1f9)
    gate1f9=_build_seg89_pair_gate_1f9(gate1f9_off,validator_off)
    clip_cleanup_off=gate1f9_off+len(gate1f9)
    clip_cleanup=_build_seg89_clip_cleanup(clip_cleanup_off,seg89_reset_off)
    measure_cleanup_off=clip_cleanup_off+len(clip_cleanup)
    measure_cleanup=_build_seg89_measure_cleanup(measure_cleanup_off,seg89_reset_off)
    payload89=(reset_sub+r15+validator+gate15+r183+gate183+r1f9+gate1f9+
               clip_cleanup+measure_cleanup)
    h89=_extend_segment(data,NE_SEG_TEXT_CORE,adapt_payload(payload89))
    data[o89+0x15c:o89+0x15f]=_near_jmp(0x15c,r15_off)
    data[o89+0x161:o89+0x164]=_near_jmp(0x161,gate15_off)
    data[o89+0x183:o89+0x186]=_near_jmp(0x183,r183_off)
    data[o89+0x19c:o89+0x1a0]=_near_jmp(0x19c,gate183_off)+b'\x90'
    data[o89+0x1f3:o89+0x1f6]=_near_jmp(0x1f3,clip_cleanup_off)
    data[o89+0x1f9:o89+0x1fc]=_near_jmp(0x1f9,r1f9_off)
    data[o89+0x211:o89+0x215]=_near_jmp(0x211,gate1f9_off)+b'\x90'
    data[o89+0x279:o89+0x27c]=_near_jmp(0x279,measure_cleanup_off)

    # Terminal: keep the original 20-column / 8px / 9px geometry and all
    # stock reveal/wrap counters.  The v0.10.0 CALL-based adapter is deliberately
    # gone.  These near-jump gates never change the caller's stack or return
    # address and only suppress the *lead* byte's draw/column advance.
    reset_off=l117
    reset_gate=_build_seg117_reset_gate(reset_off)
    scan_off=reset_off+len(reset_gate)
    scan_gate=_build_seg117_scan_gate(scan_off)
    draw_off=scan_off+len(scan_gate)
    draw_gate=_build_seg117_draw_gate(draw_off)
    final_draw_off=draw_off+len(draw_gate)
    final_draw_gate=_build_seg117_final_draw_gate(final_draw_off)
    h117=_extend_segment(data,NE_SEG_TERMINAL,adapt_payload(reset_gate+scan_gate+draw_gate+final_draw_gate))
    h117_reset=h117
    h117_scan=h117+len(reset_gate)
    h117_draw=h117+len(reset_gate)+len(scan_gate)
    h117_final_draw=h117+len(reset_gate)+len(scan_gate)+len(draw_gate)
    # At 0x492 stock code has already loaded ES:BX = terminal object.
    data[o117+0x495:o117+0x4a1]=_near_jmp(0x495,h117_reset)+b'\x90'*9
    # Run the scanner before *any* special/typewriter path so old/repainted
    # DBCS leads never consume a screen column.
    data[o117+0x4ba:o117+0x4bd]=_near_jmp(0x4ba,h117_scan)
    # Prime generic CAFont decode immediately before the stock bbox/draw block.
    data[o117+0x61b:o117+0x61e]=_near_jmp(0x61b,h117_draw)
    # <MORE> redraw bypasses 061B; repair at the common 0703 draw merge.
    data[o117+0x703:o117+0x706]=_near_jmp(0x703,h117_final_draw)

    # Item pickup: isolate the synchronous name-width calculation from the
    # shared DBCS/CAFont state.  The original far-call relocation at 51:063E is
    # deliberately left byte-for-byte intact, but execution skips over that
    # unreachable call.  This preserves the stock relocation block invariant.
    # Only the already-pushed far string pointer remains an argument, so the
    # caller cleanup changes from 8 to 4 bytes.  Actual item-name drawing later
    # in 51:031F still uses the normal pair-atomic renderer.
    pickup_width=_build_seg51_pickup_width_helper()
    h51_width=l51
    h51_full=l51+len(pickup_width)
    pickup_full=_build_seg51_full_slots_retry(h51_full)
    h51=_extend_segment(data,NE_SEG_ITEM,adapt_payload(pickup_width+pickup_full))
    if h51!=h51_width:
        raise ValueError('unexpected segment51 helper base')
    # 0634 pushl name remains.  0638..063C becomes CALL helper / JMP 0642.
    data[o51+0x638:o51+0x63d]=_near_call(0x638,h51_width)+bytes.fromhex('eb05')
    data[o51+0x642:o51+0x645]=bytes.fromhex('83c404')
    # If all eight pickup slots are active, do not re-enter cleanup from inside
    # the pickup transaction.  Mark one slot for expiry and let the stock next
    # frame updater release it normally.
    data[o51+0x70b:o51+0x70f]=_near_jmp(0x70b,h51_full)+b'\x90'

    # Pickup GUMP geometry remains the v0.10.14 safe layout.
    # +0x29 (=41) guarantees >=4px right margin after 28px tile rounding.
    data[o51+0x645:o51+0x648]=bytes.fromhex('052900')

    # v0.10.51 EVENT-CACHE-MISS diagnostic: the exact failing sequence is now
    # restart -> first mission briefing -> event, while restart -> save-load
    # -> event succeeds.  The successful v0.10.49 trace identifies that event
    # specifically as 22:3A75 -> 143:3F77.  Leave briefing and every other FMV
    # path stock; force only this confirmed event entry back to an object4 cache
    # MISS.  Unlike v0.10.48 this never prefetches a frame.
    if _internal_reloc_target(data,NE_SEG_FMV_CALLERS,0x3a94)!=(0x03,0x00,NE_SEG_FMV,0x4060):
        raise ValueError('unexpected 143:4060 relocation at 22:3a94')
    if _internal_reloc_target(data,NE_SEG_FMV_CALLERS,0x3aea)!=(0x03,0x00,NE_SEG_FMV,0x4169):
        raise ValueError('unexpected 143:4169 relocation at 22:3aea')
    if _internal_reloc_target(data,NE_SEG_FMV,0x34e9)!=(0x03,0x00,NE_SEG_FONT_TEXT,0x0148):
        raise ValueError('unexpected CAFont constructor relocation at 143:34e9')
    if _internal_reloc_target(data,NE_SEG_FMV,0x350a)!=(0x03,0x00,NE_SEG_FMV_PARSER,0x0239):
        raise ValueError('unexpected subtitle preprocessor relocation at 143:350a')
    for segno,src in sorted(expected_3f77):
        if _internal_reloc_target(data,segno,src)!=(0x03,0x00,NE_SEG_FMV,0x3f77):
            raise ValueError(f'unexpected stock 143:3F77 relocation at {segno}:{src:04x}')

    # Add a tiny helper to segment15.  It looks up only object4's existing
    # cache slot and releases it via the stock cache allocator.
    h15_evict=l15
    evict15,evict_free_src=_build_seg15_obj4_evict_helper(h15_evict)
    got15=_extend_segment_with_internal_relocs(
        data,NE_SEG_RESOURCE_CACHE,adapt_payload(evict15),
        add=[(evict_free_src,sn(14),0x091a)])
    if got15!=h15_evict:
        raise ValueError('unexpected segment15 object4-evict helper base')

    # Retarget ONLY the confirmed problematic event caller 22:3A75.  The first
    # mission briefing and the other four 3F77 callers remain byte/relocation
    # stock, so this is a clean A/B test of the cache state at event entry.
    h22_force_miss=l22
    miss22,miss_call_src,miss_jmp_src=_build_seg22_obj4_force_miss_wrapper(h22_force_miss)
    got22=_extend_segment_with_internal_relocs(
        data,NE_SEG_FMV_CALLERS,miss22,
        retarget={0x3a75:(NE_SEG_FMV_CALLERS,h22_force_miss)},
        add=[(miss_call_src,NE_SEG_RESOURCE_CACHE,h15_evict),
             (miss_jmp_src,NE_SEG_FMV,0x3f77)])
    if got22!=h22_force_miss:
        raise ValueError('unexpected segment22 force-miss wrapper base')
    # Prove the four non-test 3F77 callers stayed on the original constructor.
    for segno,src in sorted(expected_3f77-{(sn(22),0x3a75)}):
        if _internal_reloc_target(data,segno,src)!=(0x03,0x00,NE_SEG_FMV,0x3f77):
            raise ValueError(f'non-test 3F77 caller changed at {segno}:{src:04x}')
    if _internal_reloc_target(data,sn(22),0x3a75)!=(0x03,0x00,NE_SEG_FMV_CALLERS,h22_force_miss):
        raise ValueError('failed event-only object4 force-miss retarget at 22:3a75')
    if _internal_reloc_target(data,NE_SEG_RESOURCE_CACHE,evict_free_src)!=(0x03,0x00,sn(14),0x091a):
        raise ValueError('failed stock cache-free relocation')
    if _internal_reloc_target(data,NE_SEG_FMV_CALLERS,miss_call_src)!=(0x03,0x00,NE_SEG_RESOURCE_CACHE,h15_evict):
        raise ValueError('failed object4 evict-helper relocation')
    if _internal_reloc_target(data,NE_SEG_FMV_CALLERS,miss_jmp_src)!=(0x03,0x00,NE_SEG_FMV,0x3f77):
        raise ValueError('failed 143:3F77 tail-jump relocation')

    # v0.10.73 EXPERIMENTAL: 22:3A94 uses a distinct 143:4060 movie
    # constructor and object18. The v0.10.51 workaround covered object4
    # ONLY at 22:3A75. Repeated Weasel/shop movies can exercise the second
    # cache key; clear that object18 entry *before* 22:3A94, using the same
    # stock 14:091A resource-free interface, then tail jump to untouched 4060.
    # Never evict object4 here; leave every other FMV caller as in v0.10.72.
    h15_evict18=_seg_info(data,NE_SEG_RESOURCE_CACHE)[2]
    evict18,free18_src=_build_seg15_obj18_evict_helper(h15_evict18)
    if _extend_segment_with_internal_relocs(data,NE_SEG_RESOURCE_CACHE,adapt_payload(evict18),
                                              add=[(free18_src,sn(14),0x091a)])!=h15_evict18:
        raise ValueError('object18 eviction code append failed')
    h22_force_miss18=_seg_info(data,NE_SEG_FMV_CALLERS)[2]
    miss18,call18_src,jmp18_src=_build_seg22_obj18_force_miss_wrapper(h22_force_miss18)
    if _extend_segment_with_internal_relocs(data,NE_SEG_FMV_CALLERS,miss18,
            retarget={0x3a94:(NE_SEG_FMV_CALLERS,h22_force_miss18)},
            add=[(call18_src,NE_SEG_RESOURCE_CACHE,h15_evict18),
                 (jmp18_src,NE_SEG_FMV,0x4060)])!=h22_force_miss18:
        raise ValueError('object18 force-MISS wrapper append failed')
    if _internal_reloc_target(data,sn(22),0x3a94)!=(0x03,0x00,sn(22),h22_force_miss18):
        raise ValueError('22:3A94 object18 route verification failed')
    if _internal_reloc_target(data,sn(22),call18_src)!=(0x03,0x00,sn(15),h15_evict18):
        raise ValueError('object18 wrapper cache-call relocation failed')
    if _internal_reloc_target(data,sn(22),jmp18_src)!=(0x03,0x00,sn(143),0x4060):
        raise ValueError('object18 wrapper original 4060 target not preserved')
    if _internal_reloc_target(data,sn(15),free18_src)!=(0x03,0x00,sn(14),0x091a):
        raise ValueError('object18 stock allocator free interface not preserved')

    # FMV: object4 and opening/4060 object18 are MonaS10 10x10 / advance11. Keep the stock 600px subtitle surface.
    # AVI continues to use the original configured CD/ISO path; only the TXT
    # constructor receives the game-local FLICS\*.TXT path.
    overlay_font_select=_build_seg143_overlay_font_select()
    seg143_payload=SEG143_LOCAL_SUB_HELPER+SEG143_SENTINEL_SKIP_HELPER+overlay_font_select
    h143=_extend_segment(data,NE_SEG_FMV,seg143_payload)
    h143_sentinel=h143+len(SEG143_LOCAL_SUB_HELPER)
    h143_overlay_font=h143_sentinel+len(SEG143_SENTINEL_SKIP_HELPER)
    # Respect the stock per-movie subtitle gate.  The common full-screen movie
    # constructors (143:3F77/4060) copy the global subtitles setting into +BE,
    # while the distinct in-game/alternate movie constructor at 143:4169
    # deliberately initializes +BE to zero.  v0.10.23 forced +BE=1 here and
    # therefore attached the TXT/subtitle object to movie modes that the DOS
    # engine intentionally kept subtitle-free; user runtime testing showed that
    # those in-game event movies then failed to play.  Keep the original CMP/JZ
    # gate byte-for-byte and only redirect the TXT path when +BE is already set.
    data[o143+0x31fa:o143+0x3202]=bytes.fromhex('2683bfbe0000741e')
    data[o143+0x3202:o143+0x320b]=(_near_call(0x3202,h143)+b'\x16\x50\x66\x6a\x00\x90')

    # FMV record creation still needs a non-zero rendered-width field.  v0.10.19
    # passed a NULL font here to skip the stock byte-wise loop; that stopped the
    # crash but also left record +24h at zero, so subtitles were never displayed.
    # Select a separate stock-sized font only for the exact 143:4060 overlay
    # marker.  At 34E0 ES:BX is still the movie pointer.  The helper returns
    # font index 4 or 18; the caller pushes index then zero, producing the
    # same stack layout as stock pushd 00040000h.  No relocation is added.
    data[o143+0x34e0:o143+0x34e6]=_near_call(0x34e0,h143_overlay_font)+bytes.fromhex('506a00')
    # Restore the original font object pointer argument to the subtitle parser.
    data[o143+0x34fd:o143+0x3503]=bytes.fromhex('6626ffb7a800')
    data[o144+0x2ec:o144+0x357]=_build_seg144_dbc_width_inline()

    # The record width stored by segment144 is already DBCS-safe, so restore the
    # stock (600 - record_width) / 2 centering formula byte-for-byte.  This also
    # removes the former out-of-line FMV centering helper entirely.
    data[o143+0x1e65:o143+0x1e72]=bytes.fromhex('66b858020000662b46f866d1e8')

    # Keep segment144's line parser byte-for-byte stock.  Translated local lines
    # begin with '.~', which stock explicitly accepts because the first byte is
    # '.'.  Strip only that two-byte marker immediately before the normal draw
    # gate, then resume at the original LES BX,[BP+6] semantic state.
    data[o143+0x1e51:o143+0x1e54]=_near_call(0x1e51,h143_sentinel)

    # Object18 uses the same 10x10 resource contract as object4; CAFont's stock +1
    # x-spacing therefore gives both paths an 11px logical advance. Index 18 is
    # inside the engine's <32 font table and its stock FONTS.FLX slot is empty.
    data[o145+(0x489a if digital else 0x48ec)+OVERLAY_FMV_FONT_OBJECT*2:o145+(0x489a if digital else 0x48ec)+OVERLAY_FMV_FONT_OBJECT*2+2]=bytes.fromhex('0100')
    data[o145+(0x48da if digital else 0x492c)+OVERLAY_FMV_FONT_OBJECT*2:o145+(0x48da if digital else 0x492c)+OVERLAY_FMV_FONT_OBJECT*2+2]=bytes.fromhex('0000')

    exe.write_bytes(data)
    return {'seg51_pickup_width':h51_width,'seg51_full_slots_retry':h51_full,
            'seg100_helper':h100,'seg100_peek':peek_frame,'seg100_consume':consume_frame,
            'seg89_helper':h89,'seg89_state_reset':seg89_reset_off,'seg89_string_reset':r15_off,
            'seg89_pair_validator':validator_off,'seg89_string_pair_gate':gate15_off,
            'seg89_0183_reset':r183_off,'seg89_0183_pair_gate':gate183_off,
            'seg89_01f9_reset':r1f9_off,'seg89_01f9_pair_gate':gate1f9_off,
            'seg89_clip_cleanup':clip_cleanup_off,'seg89_measure_cleanup':measure_cleanup_off,
            'seg117_reset':h117_reset,'seg117_scan_gate':h117_scan,
            'seg117_draw_gate':h117_draw,'seg117_final_draw_gate':h117_final_draw,
            'fmv_event_only_obj4_cache_miss':True,'fmv_event_test_caller':'22:3A75','seg15_obj4_evict':h15_evict,'seg22_obj4_force_miss':h22_force_miss,'fmv_prefetch':False,'fmv_diag_logging':False,
            'fmv_4060_obj18_cache_miss_trial':True,'fmv_4060_test_caller':'22:3A94','seg15_obj18_evict':h15_evict18,'seg22_obj18_force_miss':h22_force_miss18,
            'seg143_local_sub':h143,'seg143_fmv_sentinel_skip':h143_sentinel,'seg143_overlay_font_select':h143_overlay_font,
            'seg144_stock_text_parser':0x421,'seg144_width_precompute_dbcs_safe':True,'item_box_padding':0x29,
            'fmv_center_axis':320,'fmv_surface_width':600,'fmv_surface_screen_x':20,'state_base':dbase}


DIGITAL_EXE_STRING_OFFSETS = {'0xE6811': 942047, '0xE681D': 942059, '0xE6827': 942069, '0xE6831': 942079, '0xE6841': 942095, '0xE684D': 942107, '0xE685E': 942124, '0xE6866': 942132, '0xE6879': 942151, '0xE688A': 942168, '0xE6899': 942183, '0xE68A9': 942199, '0xE68B4': 942210, '0xE68BF': 942221, '0xE68CA': 942232, '0xE68D4': 942242, '0xE68E0': 942254, '0xE68E8': 942262, '0xE68FB': 942281, '0xE690D': 942299, '0xE6919': 942311, '0xE6925': 942323, '0xE692F': 942333, '0xE6939': 942343, '0xE70A4': 944242, '0xE70AC': 944250, '0xE881A': 950246, '0xEA3CE': 957308, '0xEA3DF': 957325, '0xEA3F1': 957343, '0xEA3F9': 957351, '0xEA408': 957366, '0xEA41B': 957385, '0xEA427': 957397, '0xEA433': 957409}


def patch_exe_strings(exe:Path, base_dir:Path, mapping:dict[str,bytes])->int:
    cat=load_catalog(base_dir/'translations/exe_items_ui_ko.csv')
    data=bytearray(exe.read_bytes()); done=0
    count=_parse_ne(data)[3]
    if count not in (145,146): raise ValueError('unsupported EXE string layout')
    digital=count==145
    for e in cat.get('entries',[]):
        ko=str(e.get('ko',''))
        if not ko: continue
        off=int(e['offset']); cap=int(e['max_bytes']); en=str(e['en']).encode('ascii')
        if digital:
            if e['id'] not in DIGITAL_EXE_STRING_OFFSETS:
                raise ValueError(f'unknown digital EXE string slot: {e["id"]}')
            off=DIGITAL_EXE_STRING_OFFSETS[e['id']]
        # Renderer patch changes code segments only; these supported DATA offsets stay fixed.
        if bytes(data[off:off+cap])!=en:
            raise ValueError(f'EXE string guard mismatch: {e["id"]}')
        enc=encode_text(ko,mapping)
        if len(enc)>cap: raise ValueError(f'EXE translation too long: {e["id"]}')
        data[off:off+cap]=enc+b'\0'*(cap-len(enc))
        done+=1
    exe.write_bytes(data)
    return done


def patch_usecode(path:Path, base_dir:Path, mapping:dict[str,bytes])->int:
    cat=load_catalog(base_dir/'translations/usecode_ko.csv')
    hdr,objs=read_flx(path); done=0
    for e in cat.get('entries',[]):
        ko=str(e.get('ko',''))
        if not ko: continue
        cls=int(e['class']); off=int(e['offset']); cap=int(e['max_bytes'])
        if cls>=len(objs) or not objs[cls]: raise ValueError(f'missing usecode class {cls}')
        d=bytearray(objs[cls]); en=str(e['en']).encode('ascii')
        if d[off]!=0x0d or struct.unpack_from('<H',d,off+1)[0]!=cap or bytes(d[off+3:off+3+cap])!=en or d[off+3+cap]!=0:
            raise ValueError(f'USECODE string guard mismatch: {e["id"]}')
        enc=encode_text(ko,mapping)
        if len(enc)>cap: raise ValueError(f'USECODE translation too long: {e["id"]} ({len(enc)}>{cap})')
        # Keep opcode, declared literal size and all following bytecode offsets
        # byte-for-byte stable. Embedded NUL terminates the visible C string;
        # remaining bytes stay inside the original declared literal slot.
        start=off+3
        d[start:start+cap+1]=enc+b'\0'*(cap+1-len(enc))
        objs[cls]=bytes(d); done+=1
    write_flx(path,hdr,objs)
    return done


def _font_color(frames:list[Frame|None])->int:
    candidates=[]
    if len(frames)>65 and frames[65]: candidates.append(frames[65])
    candidates += [f for f in frames[:128] if f]
    for f in candidates:
        c=Counter(v for v in f.pixels if v!=TRANSPARENT)
        if c: return c.most_common(1)[0][0]
    return 0


def _font_yoff(frames:list[Frame|None])->int:
    if len(frames)>65 and frames[65]: return frames[65].yoff
    vals=[f.yoff for f in frames[:128] if f]
    return Counter(vals).most_common(1)[0][0] if vals else 9


def _resize_binary(mask:list[int], sw:int, sh:int, tw:int, th:int)->list[int]:
    """Nearest-neighbour resize for the bundled 1-bit runtime glyph source."""
    if (sw,sh)==(tw,th): return list(mask)
    out=[0]*(tw*th)
    for y in range(th):
        sy=min(sh-1,(y*sh)//max(1,th))
        for x in range(tw):
            sx=min(sw-1,(x*sw)//max(1,tw))
            out[y*tw+x]=mask[sy*sw+sx]
    return out


def _shift_mask_y(mask:list[int], w:int, h:int, dy:int)->list[int]:
    """Translate a glyph vertically without scaling; pixels clipped at edges."""
    out=[0]*(w*h)
    for y in range(h):
        ny=y+dy
        if not 0<=ny<h: continue
        out[ny*w:(ny+1)*w]=mask[y*w:(y+1)*w]
    return out


def _mask_bbox_y(mask:list[int], w:int, h:int)->tuple[int,int]|None:
    ys=[y for y in range(h) for x in range(w) if mask[y*w+x]>=96]
    return (min(ys),max(ys)) if ys else None


def _normalize_fmv_hangul_vertical(mask:list[int], w:int, h:int)->tuple[list[int],int]:
    """Normalize the one-pixel Galmuri11 Hangul vertical jitter only.

    The bundled native 12px profile has two Hangul placement classes produced
    by the earlier per-glyph cell fitting step: 706 syllables occupy y=0..10,
    while the same 36 open-bottom syllables seen in Galmuri7 occupy y=1..10.
    Move only that y=1..10 class up by one pixel.  No scaling or stroke edits
    are performed, and Latin descenders/punctuation keep their own baseline.
    """
    if (w,h)!=(12,12):
        raise ValueError(f'unexpected FMV Galmuri11 cell: {w}x{h}')
    by=_mask_bbox_y(mask,w,h)
    if by==(1,10):
        return _shift_mask_y(mask,w,h,-1),-1
    return list(mask),0



def _normalize_monas10_hangul_vertical(mask:list[int], w:int, h:int)->tuple[list[int],int]:
    """Normalize MonaS10's two Hangul cap-line classes in the native 10x10 cell.

    The bundled profile has the same one-row placement split seen in earlier
    pixel-font sources: most Hangul occupy y=0..8, while a small subset occupies
    y=1..8.  Move only the latter class up by one row.  No scaling or stroke
    synthesis is performed.
    """
    if (w,h)!=(10,10):
        raise ValueError(f'unexpected MonaS10 FMV/item cell: {w}x{h}')
    by=_mask_bbox_y(mask,w,h)
    if by==(1,8):
        return _shift_mask_y(mask,w,h,-1),-1
    return list(mask),0


def _adjust_monas10_punctuation(mask:list[int], w:int, h:int, ch:str)->list[int]:
    """Place sentence punctuation on a 10px baseline instead of cell center.

    MonaS10's direct bitmap source centers tiny punctuation in the generic cell.
    For subtitle/UI text that makes full stops and commas float at mid-height.
    Anchor baseline punctuation near the Hangul/Latin baseline while keeping
    medial punctuation centered and quotation marks at the top.
    """
    if (w,h)!=(10,10):
        return list(mask)
    shifts={'.':4, ',':4, ':':1, ';':1}
    dy=shifts.get(ch,0)
    return _shift_mask_y(mask,w,h,dy) if dy else list(mask)


def _pack_monas10_to_item_native(mask:list[int], w:int, h:int)->tuple[list[int],int,int]:
    """Losslessly pack MonaS10 10x10 Hangul into stock object13 9x9.

    All pickup-context Korean glyphs reserve x=9 and y=9 as transparent padding.
    Removing only those padding cells preserves every visible source pixel and
    keeps the stock 9px frame + 1px CAFont spacing = 10px advance.
    """
    if (w,h)!=(10,10) or len(mask)!=100:
        raise ValueError(f'unexpected item MonaS10 source cell: {w}x{h}')
    on=lambda v: v>=96
    if any(on(mask[y*w+9]) for y in range(10)):
        raise ValueError('item MonaS10 source uses supposedly blank x=9 padding')
    if any(on(mask[9*w+x]) for x in range(10)):
        raise ValueError('item MonaS10 source uses supposedly blank y=9 padding')
    out=[0]*(9*9)
    for y in range(9):
        for x in range(9):
            out[y*9+x]=mask[y*10+x]
    return out,9,9


def _pack_monas10_overlay_native(mask:list[int], w:int, h:int, ch:str='')->tuple[list[int],int,int]:
    """Fit adjusted MonaS10 into the proven 7x9 object18 event/opening cell.

    The object18 geometry itself is deliberately not enlarged: v0.10.45 showed
    that making this object 10x10 causes the in-game event subtitle path to fail
    and crash.  We therefore preserve 7x9/advance-8 semantics and only change
    the glyph design to MonaS10.  Nearest-neighbour reduction is deterministic.
    """
    if (w,h)!=(10,10) or len(mask)!=100:
        raise ValueError(f'unexpected overlay MonaS10 source cell: {w}x{h}')
    out=_resize_binary(mask,10,10,7,9)
    # Re-anchor the baseline punctuation after reduction so it does not float.
    if ch=='.':
        out=_shift_mask_y(out,7,9,3)
    elif ch==',':
        out=_shift_mask_y(out,7,9,3)
    elif ch in (':',';'):
        out=_shift_mask_y(out,7,9,1)
    return out,7,9


def _pack_terminal_galmuri7_native(mask:list[int], w:int, h:int)->tuple[list[int],int,int,int]:
    """Pack Galmuri7 into Crusader's native 7x9 terminal frame.

    v0.10.7 fixed the stale scanline by restoring the stock 7x9 frame.
    v0.10.8 then moved the Korean raster down by two pixels at the user's
    request.  A full audit of the bundled 8px source shows exactly two vertical
    placement classes caused by the old per-glyph bbox-centering step:

      * 706 Hangul glyphs occupy source rows 0..6
      *  36 Hangul glyphs occupy source rows 1..6

    Applying the same +2 offset to both classes leaves the latter group one
    pixel lower on screen (3..8 versus 2..8).  v0.10.9 removes that jitter
    without changing any stroke: glyphs whose visible bbox is exactly y=1..6
    receive +1, while all other Hangul keep +2.  Thus every Hangul starts at
    the common terminal cap line y=2.  Pixel count and 7x9 geometry are
    preserved; no resampling, stretching, or stroke edits are performed.

    Returns (packed_mask, 7, 9, applied_dy).
    """
    if (w,h)!=(8,8) or len(mask)!=64:
        raise ValueError(f'unexpected terminal Galmuri7 source cell: {w}x{h}')
    on=lambda v: v>=96
    if any(on(mask[y*w+7]) for y in range(8)):
        raise ValueError('terminal Galmuri7 source uses supposedly blank x=7 padding')
    if any(on(mask[7*w+x]) for x in range(8)):
        raise ValueError('terminal Galmuri7 source uses supposedly blank y=7 padding')

    ys=[y for y in range(7) for x in range(7) if on(mask[y*8+x])]
    if not ys:
        dy=2
    else:
        miny,maxy=min(ys),max(ys)
        # The only source alignment anomaly in the bundled Hangul set is the
        # 36-glyph y=1..6 class. Bring only that class up by one pixel.
        dy=1 if (miny,maxy)==(1,6) else 2

    out=[0]*(7*9)
    for y in range(7):
        ny=y+dy
        if not 0<=ny<9:
            continue
        for x in range(7):
            out[ny*7+x]=mask[y*8+x]
    return out,7,9,dy



def _pack_item_galmuri9_native(mask:list[int], w:int, h:int)->tuple[list[int],int,int]:
    """Pack direct Galmuri9 10px raster into stock object13 9x9 geometry.

    The bundled 10x9 raster reserves column x=9 as transparent padding for
    every supported glyph.  Dropping only that empty padding column preserves
    every visible source pixel while restoring the stock CAFont 9px frame +
    1px spacing = 10px advance expected by the pickup renderer.
    """
    if (w,h)!=(10,9) or len(mask)!=90:
        raise ValueError(f'unexpected item Galmuri9 source cell: {w}x{h}')
    if any(mask[y*w+9]>=96 for y in range(h)):
        raise ValueError('item Galmuri9 source uses supposedly blank x=9 padding')
    out=[0]*(9*9)
    for y in range(9):
        for x in range(9):
            out[y*9+x]=mask[y*10+x]
    return out,9,9

def _catalog_char_set(base_dir:Path, filename:str, predicate=None)->set[str]:
    data=load_catalog(base_dir/'translations'/filename)
    out=set()
    for e in data.get('entries',[]):
        if predicate is not None and not predicate(e):
            continue
        out.update(ch for ch in str(e.get('ko','')) if ord(ch)>=0x80)
    return out


def _catalog_ascii_set(base_dir:Path, filename:str, predicate=None)->set[str]:
    data=load_catalog(base_dir/'translations'/filename)
    out=set()
    for e in data.get('entries',[]):
        if predicate is not None and not predicate(e):
            continue
        out.update(ch for ch in str(e.get('ko','')) if 0x20<=ord(ch)<0x7f)
    return out


def patch_fonts(path:Path, ordered_chars:list[str], render_masks, log=lambda *_:None, *, base_dir:Path|None=None)->int:
    """Append custom DBCS glyphs using context-specific native rasters.

    No Korean runtime bitmap is resampled here. Each profile is rendered from
    the source TTF directly at its final pixel size before packaging.

    * Item pickup (object 13): MonaS10 rendered at 10px, then Korean glyphs
      are packed losslessly into the stock 9x9 frame. ASCII characters used by
      pickup names are redrawn with MonaS10 while preserving each stock frame's
      original width, so the proven pickup width helper/box classes do not change.
    * FMV subtitles (object 4): MonaS10 10px / 10x10, stock spacing +1 => 11px.
      Hangul cap-line jitter is normalized and baseline punctuation is corrected.
    * Opening/4060 font (object 18): byte-identical clone of patched object4,
      MonaS10 10x10 / 11px advance. v0.10.51's event-only object4 cache eviction
      remains in place to isolate this visual-size change from the event fix.
    * Computer/terminal (object 6): Galmuri7 rendered directly at 8px, then
      packed without pixel loss into the stock 7x9 frame. The common visual
      top is normalized to y=2: ordinary glyphs keep the requested +2px shift,
      while the 36 source glyphs previously centered one row low use +1px.
      CAFont's stock +1 x-spacing preserves the native 8px advance and 9px row pitch.
    * Other runtime objects: Galmuri7 at the target object's final pixel size.
      Existing ASCII remains untouched outside object4 except the pickup-name ASCII actually used by object13.
    """
    if base_dir is None:
        raise ValueError('patch_fonts requires source base_dir for context-safe compact glyph packing')
    base_dir=Path(base_dir)
    ctx=_runtime_context_char_sets(base_dir)
    general_chars=ctx['general']
    non_fmv_chars=ctx['non_fmv']
    fmv_chars=ctx['fmv']
    pickup_chars=ctx['pickup']
    pickup_ascii=_catalog_ascii_set(
        base_dir,'exe_items_ui_ko.csv',
        lambda e: (0xE6811<=int(e.get('offset',0))<=0xE6939) or int(e.get('offset',0)) in (0xE70A4,0xE70AC))
    union=set(ordered_chars)
    if not (general_chars|non_fmv_chars|fmv_chars|pickup_chars) <= union:
        raise ValueError('context glyph set contains character outside global DBCS map')
    global_pos={ch:KOREAN_FRAME_BASE+i for i,ch in enumerate(ordered_chars)}

    hdr,objs=read_flx(path); changed=0
    stock_fmv_object4=bytes(objs[FMV_FONT_OBJECT])
    profiles={
        0:('Galmuri7',7,13,7),
        1:('Galmuri7',7,9,7),
        2:('Galmuri7',6,9,6),
        3:('Galmuri7',7,8,7),
        4:('MonaS10',10,10,10),
        5:('Galmuri7',6,13,6),
        6:('Galmuri7',8,8,8),
        7:('Galmuri7',7,9,7),
        12:('Galmuri7',3,5,3),
        13:('MonaS10',10,10,10),
        14:('Galmuri7',10,11,10),
        15:('Galmuri7',7,9,7),
        16:('Galmuri7',21,32,21),
        17:('Galmuri7',21,32,21),
    }
    ascii_fmv=[chr(i) for i in range(32,127)]
    terminal_serial_expected={}
    terminal_bbox_expected={}
    fmv_serial_expected={}
    item_serial_expected={}
    item_ascii_expected={}
    # Snapshot every real stock high-byte glyph before modification.  Some
    # Crusader fonts use these as legitimate single-byte symbols.
    stock_high_expected={}
    fmv_shifted_chars=[]
    for idx in FONT_OBJECTS:
        if idx>=len(objs) or not objs[idx]: continue
        nw,nh,frames,kind=decode_font_shape(objs[idx])
        stock_high_expected[idx]={}
        for n in range(0x80,min(0x100,len(frames))):
            f=frames[n]
            if f is not None:
                stock_high_expected[idx][n]=(f.width,f.height,f.xoff,f.yoff,f.table_unknown,bytes(f.pixels))
        color=_font_color(frames); yoff=_font_yoff(frames)
        family,fw,fh,px=profiles[idx]
        if idx==FMV_FONT_OBJECT:
            required_chars=fmv_chars
        elif idx==13:
            required_chars=pickup_chars
        elif idx==6:
            # Keep object6 conservative: it carries every non-FMV glyph because
            # shared terminal/computer paths have historically been sensitive to
            # exact class routing.  Memory savings come from bounding the tail.
            required_chars=non_fmv_chars
        else:
            required_chars=general_chars
        context_chars=[ch for ch in ordered_chars if ch in required_chars]
        request=list(context_chars)
        if idx==FMV_FONT_OBJECT:
            request=ascii_fmv+request
        masks=render_masks(request,fw,fh,family=family,px=px,mono=True)
        # v0.10.56: profile presence alone is insufficient; every required
        # non-ASCII glyph reachable in this renderer must contain visible pixels.
        blank_required=[ch for ch in context_chars if not any(v>=96 for v in masks.get(ch,()))]
        if blank_required:
            sample=' '.join(repr(ch) for ch in blank_required[:12])
            raise ValueError(f'blank required glyph raster in font {idx} ({family}): {sample}')
        frame_w,frame_h=fw,fh
        terminal_expected={}
        terminal_dy={}
        if idx==6:
            # Repack the genuine 8px Galmuri7 raster into the stock 7x9 frame.
            # Keep the requested overall downward placement, but undo the
            # one-pixel per-glyph bbox-centering jitter in the 36 short glyphs.
            packed={}
            for ch in request:
                pm,pw,ph,dy=_pack_terminal_galmuri7_native(masks[ch],fw,fh)
                packed[ch]=pm
                terminal_dy[ch]=dy
                terminal_expected[ch]=bytes(1 if v>=96 else 0 for v in pm)
                if 0xAC00<=ord(ch)<=0xD7A3:
                    ys=[y for y in range(ph) for x in range(pw) if pm[y*pw+x]>=96]
                    if ys:
                        key=(min(ys),max(ys))
                        terminal_bbox_expected[key]=terminal_bbox_expected.get(key,0)+1
            terminal_serial_expected=dict(terminal_expected)
            masks=packed
            frame_w,frame_h=7,9
            if (nw,nh)!=(7,9):
                raise ValueError(f'unexpected stock terminal font nominal size: {nw}x{nh}')
        if idx==13:
            if (nw,nh)!=(9,9):
                raise ValueError(f'unexpected stock item font nominal size: {nw}x{nh}')
            # v0.10.56 final item policy: Korean glyphs use the proven MonaS10
            # 10x10 source with lossless blank-padding trim to stock-native 9x9.
            # Every ASCII frame 0x00..0x7F remains byte-identical to stock.
            item_ascii_expected={}
            for code in range(min(0x80,len(frames))):
                sf=frames[code]
                if sf is not None:
                    item_ascii_expected[code]=(sf.table_unknown,sf.width,sf.height,sf.xoff,sf.yoff,bytes(sf.pixels))
            packed={}
            for ch in context_chars:
                mm=list(masks[ch])
                if 0xAC00<=ord(ch)<=0xD7A3:
                    mm,_dy=_normalize_monas10_hangul_vertical(mm,fw,fh)
                pm,pw,ph=_pack_monas10_to_item_native(mm,fw,fh)
                packed[ch]=pm
            masks=packed
            frame_w,frame_h=9,9
        if idx==FMV_FONT_OBJECT:
            # Normalize the 35 short Hangul glyphs to the common cap line and
            # anchor baseline punctuation.  The 10x10 cell itself is unchanged.
            for ch in context_chars:
                if 0xAC00<=ord(ch)<=0xD7A3:
                    fixed,dy=_normalize_monas10_hangul_vertical(masks[ch],fw,fh)
                    masks[ch]=fixed
                    if dy: fmv_shifted_chars.append(ch)
            for ch in ascii_fmv:
                masks[ch]=_adjust_monas10_punctuation(masks[ch],fw,fh,ch)
            yoff=0
            if len(frames)<127: frames.extend([None]*(127-len(frames)))
            for code in range(32,127):
                mask=masks[chr(code)]
                pix=bytearray([TRANSPARENT])*(fw*fh)
                for n,v in enumerate(mask):
                    if v>=96: pix[n]=color
                frames[code]=Frame(1,fw,fh,0,yoff,pix)
        # Preserve stock 0x80..0xFF glyphs.  Missing/None raw high-byte slots
        # are materialized as transparent stock-geometry frames so a raw byte
        # is always in range, but an existing glyph is never overwritten.
        if len(frames)<257: frames.extend([None]*(257-len(frames)))
        stock_blankpix=bytearray([TRANSPARENT])*(nw*nh)
        for n in range(0x80,0x100):
            if frames[n] is None:
                frames[n]=Frame(1,nw,nh,0,yoff,bytearray(stock_blankpix))
        # Bound each font directory at the highest DBCS frame that this renderer
        # can actually receive. Stock Crusader fonts already use variable frame
        # counts, so a shorter contiguous directory is normal loader input.  Every
        # frame that exists remains concrete; there are no NULL holes and no sparse
        # pointer tricks.  This specifically removes unreachable tail entries from
        # in-game fonts while leaving FMV object4 at the full range it requires.
        highest_required=max((global_pos[ch] for ch in context_chars), default=BLANK_FRAME)
        target_count=max(len(frames), BLANK_FRAME+1, highest_required+1)
        if len(frames)<target_count: frames.extend([None]*(target_count-len(frames)))
        for pos in range(KOREAN_FRAME_BASE,target_count):
            frames[pos]=Frame(1,1,1,0,0,bytearray([TRANSPARENT]))
        # Frame 256 is outside the single-byte namespace and remains the safe
        # transparent fallback for an explicitly primed but invalid DBCS pair.
        blankpix=bytearray([TRANSPARENT])*(frame_w*frame_h)
        frames[BLANK_FRAME]=Frame(1,frame_w,frame_h,0,yoff,bytearray(blankpix))
        if idx==FMV_FONT_OBJECT:
            fmv_serial_expected={ch:bytes(1 if v>=96 else 0 for v in masks[ch]) for ch in context_chars}
        if idx==13:
            item_serial_expected={ch:bytes(1 if v>=96 else 0 for v in masks[ch]) for ch in context_chars}
        for ch in context_chars:
            mask=masks[ch]
            pix=bytearray([TRANSPARENT])*(frame_w*frame_h)
            for n,v in enumerate(mask):
                if v>=96: pix[n]=color
            f=Frame(1,frame_w,frame_h,0,yoff,pix)
            frames[global_pos[ch]]=f
        if idx==FMV_FONT_OBJECT:
            out_nw,out_nh=(10,10)
        elif idx==6:
            out_nw,out_nh=(7,9)
        elif idx==13:
            out_nw,out_nh=(9,9)
        else:
            out_nw,out_nh=(nw,nh)
        # Stock-native repeated-scanline storage: original Crusader fonts
        # already point multiple rows at identical RLE data. Reusing only rows
        # WITHIN a frame preserves frame ownership and every glyph address.
        # Encode the legacy form independently and prove all decoded pixels,
        # glyph metadata, frame count and directory kind are unchanged.
        legacy_blob=encode_font_shape(out_nw,out_nh,frames,kind)
        optimized_blob=encode_font_shape(out_nw,out_nh,frames,kind,reuse_rows=True)
        if len(optimized_blob)>len(legacy_blob):
            raise ValueError(f'font {idx} RLE size unexpectedly increased')
        check_nw,check_nh,check_frames,check_kind=decode_font_shape(optimized_blob)
        if ((check_nw,check_nh,check_kind)!=(out_nw,out_nh,kind) or
                len(check_frames)!=len(frames)):
            raise ValueError(f'font {idx} RLE metadata changed')
        for frame_no,(expected,got) in enumerate(zip(frames,check_frames)):
            if expected is None:
                if got is not None:
                    raise ValueError(f'font {idx} unexpected frame {frame_no}')
            elif (got is None or
                  (expected.width,expected.height,expected.xoff,expected.yoff,
                   expected.table_unknown,bytes(expected.pixels)) !=
                  (got.width,got.height,got.xoff,got.yoff,
                   got.table_unknown,bytes(got.pixels))):
                raise ValueError(f'font {idx} RLE frame {frame_no} failed pixel/metadata check')
        objs[idx]=optimized_blob; changed+=1
        log(f'폰트 {idx} 순정식 scanline RLE: {len(legacy_blob)} -> {len(optimized_blob)} bytes '
            f'(-{len(legacy_blob)-len(optimized_blob)}), {len(frames)} frames bitwise-pixel validated')
        role='FMV' if idx==FMV_FONT_OBJECT else ('컴퓨터' if idx==6 else ('아이템' if idx==13 else '인게임'))
        if idx==6:
            extra=f' / stock-native 7x9 / Hangul cap-line y=2 / y+1={sum(1 for ch,v in terminal_dy.items() if 0xAC00<=ord(ch)<=0xD7A3 and v==1)}자, y+2={sum(1 for ch,v in terminal_dy.items() if 0xAC00<=ord(ch)<=0xD7A3 and v==2)}자 / no resampling'
        elif idx==FMV_FONT_OBJECT:
            extra=f' / MonaS10 native 10x10 / Hangul cap-line y=0 / -1px 정렬 {len(fmv_shifted_chars)}자 / punctuation baseline fixed / advance 11'
        elif idx==13:
            extra=' / MonaS10 -> stock-native 9x9 / Hangul padding trim lossless / stock ASCII 0x00..0x7F byte-identical'
        else:
            extra=''
        log(f'폰트 {idx}: {family} {px}px direct / {frame_w}x{frame_h} / {role} / 실사용 {len(context_chars)}/{len(ordered_chars)}자 / bounded concrete directory {len(frames)} frames{extra}')

    # v0.10.56: opening/4060 object18 remains intentionally identical to the same
    # MonaS10 10x10 resource as object4.  Keep the selector/call graph unchanged
    # and preserve the v0.10.51 event-only object4 cache-MISS stabilization.
    if OVERLAY_FMV_FONT_OBJECT >= len(objs):
        raise ValueError('FONTS.FLX has no object18 slot')
    if objs[OVERLAY_FMV_FONT_OBJECT]:
        raise ValueError('stock overlay font slot object18 is unexpectedly non-empty')
    if not objs[FMV_FONT_OBJECT]:
        raise ValueError('patched object4 unexpectedly empty before object18 clone')
    objs[OVERLAY_FMV_FONT_OBJECT]=bytes(objs[FMV_FONT_OBJECT])
    changed+=1
    log(f'폰트 {OVERLAY_FMV_FONT_OBJECT}: object4 byte-clone / MonaS10 native 10x10 / advance 11 / opening-4060 selector unchanged')
    write_flx(path,hdr,objs)

    # Re-open and prove opening object18 is byte-identical to object4.  This keeps
    # glyph pixels, punctuation alignment, frame count and geometry exactly in sync.
    _vh,_vo=read_flx(path)
    onw2,onh2,ofr2,ok2=decode_font_shape(_vo[OVERLAY_FMV_FONT_OBJECT])
    if (onw2,onh2)!=(10,10):
        raise ValueError(f'serialized object18 nominal mismatch: {onw2}x{onh2}')
    if bytes(_vo[OVERLAY_FMV_FONT_OBJECT])!=bytes(_vo[FMV_FONT_OBJECT]):
        raise ValueError('object18 is not byte-identical to patched object4')
    log(f'object18 직렬화 검증: nominal=10x10 / object4 byte-identical / advance=11 / mismatch=0')
    _nw,_nh,_vf,_kind=decode_font_shape(_vo[6])
    if (_nw,_nh)!=(7,9):
        raise ValueError(f'serialized terminal nominal mismatch: {_nw}x{_nh}')
    bad_dims=[]; bad_pixels=[]; bad_blank=[]
    terminal_bbox_classes={}
    f=_vf[BLANK_FRAME] if len(_vf)>BLANK_FRAME else None
    if f is None or (f.width,f.height)!=(7,9) or any(v!=TRANSPARENT for v in f.pixels):
        bad_blank.append(BLANK_FRAME)
    terminal_chars=[ch for ch in ordered_chars if ch in non_fmv_chars]
    for ch in terminal_chars:
        f=_vf[global_pos[ch]]
        if f is None or (f.width,f.height,f.xoff,f.yoff)!=(7,9,0,0):
            bad_dims.append(ch); continue
        actual=bytes(1 if v!=TRANSPARENT else 0 for v in f.pixels)
        expected=terminal_serial_expected[ch]
        if actual!=expected:
            bad_pixels.append(ch)
        if 0xAC00<=ord(ch)<=0xD7A3:
            ys=[y for y in range(f.height) for x in range(f.width)
                if f.pixels[y*f.width+x]!=TRANSPARENT]
            if ys:
                key=(min(ys),max(ys))
                terminal_bbox_classes[key]=terminal_bbox_classes.get(key,0)+1
    if terminal_bbox_classes!=terminal_bbox_expected:
        raise ValueError(f'terminal Hangul vertical alignment mismatch: actual={terminal_bbox_classes!r} expected={terminal_bbox_expected!r}')
    if bad_blank or bad_dims or bad_pixels:
        raise ValueError(
            f'serialized terminal font verification failed: '
            f'blank={len(bad_blank)} dims={len(bad_dims)} pixels={len(bad_pixels)}')
    if '보' in terminal_chars:
        f=_vf[global_pos['보']]
        rows=[]
        for y in range(f.height):
            bits=0
            for x in range(f.width):
                if f.pixels[y*f.width+x]!=TRANSPARENT:
                    bits |= 1 << (7-x)
            rows.append(f'{bits:02X}')
        log('터미널 object6 직렬화 검증: nominal=7x9 / custom=7x9 / Hangul context top y=2 / sparse-context frames verified / blank256=PASS / stock-high preserved / 보='+'/'.join(rows))

    # FMV object4: verify the exact MonaS10 10x10 pixels after serialization.
    # Object18 is required to be byte-identical to object4 above, so this single
    # pixel audit covers opening, mission, timed and in-game FMV subtitles.
    fnw,fnh,fframes,fkind=decode_font_shape(_vo[FMV_FONT_OBJECT])
    if (fnw,fnh)!=(10,10):
        raise ValueError(f'serialized FMV nominal mismatch: {fnw}x{fnh}')
    fmv_bad=[]
    fmv_context=[ch for ch in ordered_chars if ch in fmv_chars]
    for ch in fmv_context:
        f=fframes[global_pos[ch]]
        if f is None or (f.width,f.height,f.xoff,f.yoff)!=(10,10,0,0):
            fmv_bad.append(ch); continue
        actual=bytes(1 if v!=TRANSPARENT else 0 for v in f.pixels)
        if actual!=fmv_serial_expected[ch]: fmv_bad.append(ch)
    ascii_bad=[]
    ascii_masks=render_masks(ascii_fmv,10,10,family='MonaS10',px=10,mono=True)
    for ch in ascii_fmv:
        ascii_masks[ch]=_adjust_monas10_punctuation(ascii_masks[ch],10,10,ch)
        f=fframes[ord(ch)]
        if f is None or (f.width,f.height,f.xoff,f.yoff)!=(10,10,0,0):
            ascii_bad.append(ch); continue
        actual=bytes(1 if v!=TRANSPARENT else 0 for v in f.pixels)
        expected=bytes(1 if v>=96 else 0 for v in ascii_masks[ch])
        if actual!=expected: ascii_bad.append(ch)
    hangul_bbox={}
    for ch in fmv_context:
        if not (0xAC00<=ord(ch)<=0xD7A3): continue
        f=fframes[global_pos[ch]]
        ys=[y for y in range(10) for x in range(10) if f.pixels[y*10+x]!=TRANSPARENT]
        if ys:
            key=(min(ys),max(ys)); hangul_bbox[key]=hangul_bbox.get(key,0)+1
    def _fy(ch):
        f=fframes[ord(ch)]; ys=[y for y in range(f.height) for x in range(f.width) if f.pixels[y*f.width+x]!=TRANSPARENT]
        return (min(ys),max(ys)) if ys else None
    punct_expected={'.':(8,8), ',':(8,9), ':':(2,8), ';':(2,9), '·':None}
    # Middle dot is a DBCS/non-ASCII glyph and is checked through fmv_serial_expected.
    punct_actual={ch:_fy(ch) for ch in '.,:;'}
    if fmv_bad or ascii_bad or any(k[0]!=0 for k in hangul_bbox) or punct_actual!={'.':(8,8), ',':(8,9), ':':(2,8), ';':(2,9)}:
        raise ValueError(f'FMV MonaS10 serialization/alignment mismatch: korean={len(fmv_bad)} ascii={len(ascii_bad)} bbox={hangul_bbox!r} punct={punct_actual!r}')
    log(f'FMV object4 직렬화 검증: MonaS10 nominal=10x10 / Hangul top y=0 / -1px 정렬 {len(fmv_shifted_chars)}자 / period=8 / comma=8..9 / colon=2..8 / semicolon=2..9')

    # Item object13: verify every custom glyph survives FLX encoding exactly.
    inw,inh,iframes,ikind=decode_font_shape(_vo[13])
    if (inw,inh)!=(9,9):
        raise ValueError(f'serialized item nominal mismatch: {inw}x{inh}')
    item_bad=[]
    pickup_context=[ch for ch in ordered_chars if ch in pickup_chars]
    for ch in pickup_context:
        f=iframes[global_pos[ch]]
        if f is None or (f.width,f.height,f.xoff,f.yoff)!=(9,9,0,0):
            item_bad.append(ch); continue
        actual=bytes(1 if v!=TRANSPARENT else 0 for v in f.pixels)
        if actual!=item_serial_expected[ch]: item_bad.append(ch)
    item_ascii_bad=[]
    for code,exp in item_ascii_expected.items():
        f=iframes[code]
        if f is None:
            item_ascii_bad.append(code); continue
        actual=(f.table_unknown,f.width,f.height,f.xoff,f.yoff,bytes(f.pixels))
        if actual!=exp: item_ascii_bad.append(code)
    if item_bad or item_ascii_bad:
        raise ValueError(f'item object13 serialization mismatch: korean={len(item_bad)} ascii={len(item_ascii_bad)}')
    log(f'아이템 object13 직렬화 검증: nominal=9x9 / MonaS10 Korean={len(item_serial_expected)} / stock ASCII 0x00..0x7F preserved byte-identical / mismatch=0')

    # Context-bounded safety: every frame that is reachable in a renderer is
    # concrete and every required glyph exists with native geometry. Characters
    # outside that renderer's directory are intentionally unreachable, matching
    # the variable-length frame directories used by stock fonts.
    compact_bad=[]; placeholder_count=0; frame_counts={}
    for idx in FONT_OBJECTS:
        _nw2,_nh2,_fr2,_k2=decode_font_shape(_vo[idx])
        frame_counts[idx]=len(_fr2)
        required=(fmv_chars if idx==FMV_FONT_OBJECT else
                  pickup_chars if idx==13 else
                  non_fmv_chars if idx==6 else general_chars)
        for ch in required:
            pos=global_pos[ch]
            if pos>=len(_fr2) or _fr2[pos] is None:
                compact_bad.append((idx,ch,'required-missing')); continue
            f=_fr2[pos]
            is_placeholder=(f.width,f.height,f.xoff,f.yoff)==(1,1,0,0) and all(v==TRANSPARENT for v in f.pixels)
            if is_placeholder:
                compact_bad.append((idx,ch,'required-placeholder'))
        for pos in range(KOREAN_FRAME_BASE,len(_fr2)):
            f=_fr2[pos]
            if f is None:
                compact_bad.append((idx,pos,'null-frame')); continue
            ch=ordered_chars[pos-KOREAN_FRAME_BASE] if pos-KOREAN_FRAME_BASE<len(ordered_chars) else None
            if ch not in required:
                is_placeholder=(f.width,f.height,f.xoff,f.yoff)==(1,1,0,0) and all(v==TRANSPARENT for v in f.pixels)
                if not is_placeholder:
                    compact_bad.append((idx,ch,'unused-not-placeholder'))
                else:
                    placeholder_count+=1
    if compact_bad:
        raise ValueError(f'context-bounded font verification failed: {compact_bad[:20]!r}')
    log(f'컨텍스트별 bounded font 검증: global={len(ordered_chars)} / general={len(general_chars)} / non-FMV={len(non_fmv_chars)} / FMV={len(fmv_chars)} / pickup={len(pickup_chars)} / frame-counts={frame_counts} / in-range placeholder={placeholder_count} / NULL=0 / mismatch=0')

    # Cross-object regression: every real stock 0x80..0xFF glyph that existed
    # before patching must survive with identical geometry and pixels.
    high_bad=[]; high_kept=0
    for idx,expected_map in stock_high_expected.items():
        _nw2,_nh2,_fr2,_k2=decode_font_shape(_vo[idx])
        for n,sig in expected_map.items():
            if n>=len(_fr2) or _fr2[n] is None:
                high_bad.append((idx,n,'missing')); continue
            f=_fr2[n]
            got=(f.width,f.height,f.xoff,f.yoff,f.table_unknown,bytes(f.pixels))
            if got!=sig:
                high_bad.append((idx,n,'changed'))
            else:
                high_kept+=1
        if len(_fr2)<=BLANK_FRAME or _fr2[BLANK_FRAME] is None or any(v!=TRANSPARENT for v in _fr2[BLANK_FRAME].pixels):
            high_bad.append((idx,BLANK_FRAME,'fallback-not-blank'))
    if high_bad:
        raise ValueError(f'stock high-byte font preservation failed: {high_bad[:20]!r}')
    log(f'원본 0x80..0xFF 확장 글리프 보존 검증: {high_kept} frames semantic mismatch=0 / frame256 fallback blank=PASS')
    return changed


def audit_catalogs(base_dir:Path)->dict:
    out={}
    for fn in ('exe_items_ui_ko.csv','usecode_ko.csv'):
        data=load_catalog(base_dir/'translations'/fn)
        translated=[e for e in data.get('entries',[]) if e.get('ko')]
        overflow=[e['id'] for e in translated if _enc_len(str(e['ko']))>int(e['max_bytes'])]
        out[fn]={'translated':len(translated),'overflow':overflow}
    return out


def audit_item_pickup_layout(font_path:Path, base_dir:Path, ordered_chars:list[str], padding:int=0x29)->dict:
    """Verify Korean pickup names stay inside the segment51 clear rectangle.

    Stock segment51 draws the name at gump x+66. Its right edge is rounded to
    28px tiles using W=floor((measured+padding)/28)*28+56. Object13 CAFont
    metrics contribute each serialized frame width plus stock x-spacing (+1).
    """
    _hdr,objs=read_flx(font_path)
    nw,nh,frames,_kind=decode_font_shape(objs[13])
    if (nw,nh)!=(9,9):
        raise ValueError(f'item pickup font nominal mismatch: {nw}x{nh}')
    index={ch:KOREAN_FRAME_BASE+i for i,ch in enumerate(ordered_chars)}
    def width(text:str)->int:
        total=0
        for ch in text:
            if ord(ch)<0x80:
                n=ord(ch)
            else:
                if ch not in index:
                    raise ValueError(f'item pickup glyph not in charset: {ch!r}')
                n=index[ch]
            if n>=len(frames) or frames[n] is None:
                raise ValueError(f'item pickup missing font frame for {ch!r}')
            total += frames[n].width + 1
        return total
    cat=load_catalog(base_dir/'translations/exe_items_ui_ko.csv')
    def state_free_width(text:str)->int:
        # Must stay bit-for-bit equivalent to _build_seg51_pickup_width_helper.
        # The helper only needs to preserve the 28px-rounded popup class, not
        # the exact CAFont metric for each ASCII glyph.
        return sum(10 if ord(ch)>=0x80 else 6 for ch in text)
    details=[]
    for e in cat.get('entries',[]):
        off=int(e.get('offset',0))
        if not (0xE6811<=off<=0xE6939):
            continue
        text=str(e.get('ko',''))
        w=width(text)
        sw=state_free_width(text)
        actual_box=((w+padding)//28 + 2)*28
        box=((sw+padding)//28 + 2)*28
        margin=box-(66+w)
        details.append({'id':e['id'],'text':text,'width':w,'state_free_width':sw,
                        'actual_metric_box':actual_box,'box':box,'right_margin':margin})
    if not details:
        raise ValueError('item pickup catalog rows missing')
    class_bad=[d for d in details if d['box']!=d['actual_metric_box']]
    if class_bad:
        raise ValueError(f'pickup state-free popup-class mismatch: {class_bad!r}')
    min_margin=min(d['right_margin'] for d in details)
    max_box=max(d['box'] for d in details)
    if min_margin<4:
        bad=[d for d in details if d['right_margin']<4]
        raise ValueError(f'item pickup text exceeds safe clear rect: {bad!r}')
    if max_box>168:
        raise ValueError(f'item pickup box exceeds stock-observed 168px size: {max_box}')
    return {'padding':padding,'text_x':66,'min_right_margin':min_margin,'max_box':max_box,
            'popup_class_mismatch':0,'details':details}
