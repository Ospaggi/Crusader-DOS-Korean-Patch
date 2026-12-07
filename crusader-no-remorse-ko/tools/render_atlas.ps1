param(
  [Parameter(Mandatory=$true)][string]$CharsFile,
  [Parameter(Mandatory=$true)][string]$Family,
  [Parameter(Mandatory=$true)][int]$PixelSize,
  [Parameter(Mandatory=$true)][int]$CellWidth,
  [Parameter(Mandatory=$true)][int]$CellHeight,
  [Parameter(Mandatory=$true)][int]$Columns,
  [int]$Padding = 6,
  [Parameter(Mandatory=$true)][string]$Output,
  [switch]$Monochrome
)
Add-Type -AssemblyName System.Drawing
$chars = [System.IO.File]::ReadAllLines($CharsFile, [System.Text.Encoding]::UTF8)
$rows = [Math]::Max(1, [Math]::Ceiling($chars.Count / [double]$Columns))
$RenderWidth = $CellWidth + 2 * $Padding
$RenderHeight = $CellHeight + 2 * $Padding
$bmp = New-Object System.Drawing.Bitmap($($RenderWidth * $Columns), $($RenderHeight * $rows), [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.Clear([System.Drawing.Color]::Black)
$g.PageUnit = [System.Drawing.GraphicsUnit]::Pixel
if ($Monochrome) { $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::SingleBitPerPixelGridFit }
else { $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit }
$font = New-Object System.Drawing.Font($Family, $PixelSize, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
if ($font.Name -ne $Family -and -not ($font.Name -like "*$Family*")) {
  throw "Required font '$Family' is not installed. Actual font: '$($font.Name)'"
}
$fmt = New-Object System.Drawing.StringFormat
$fmt.Alignment = [System.Drawing.StringAlignment]::Center
$fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
$fmt.FormatFlags = [System.Drawing.StringFormatFlags]::NoWrap
for ($i=0; $i -lt $chars.Count; $i++) {
  $x = ($i % $Columns) * $RenderWidth
  $y = [Math]::Floor($i / $Columns) * $RenderHeight
  $rect = New-Object System.Drawing.RectangleF($x,$y,$RenderWidth,$RenderHeight)
  $g.DrawString($chars[$i],$font,[System.Drawing.Brushes]::White,$rect,$fmt)
}
$bmp.Save($Output,[System.Drawing.Imaging.ImageFormat]::Bmp)
$fmt.Dispose(); $font.Dispose(); $g.Dispose(); $bmp.Dispose()
