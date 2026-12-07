param(
  [Parameter(Mandatory=$true)][string]$Text,
  [Parameter(Mandatory=$true)][string]$Family,
  [Parameter(Mandatory=$true)][int]$PixelSize,
  [Parameter(Mandatory=$true)][int]$Width,
  [Parameter(Mandatory=$true)][int]$Height,
  [Parameter(Mandatory=$true)][string]$Output,
  [switch]$Monochrome
)
Add-Type -AssemblyName System.Drawing
$bmp = New-Object System.Drawing.Bitmap($Width, $Height, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.Clear([System.Drawing.Color]::Black)
$g.PageUnit = [System.Drawing.GraphicsUnit]::Pixel
if ($Monochrome) {
  $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::SingleBitPerPixelGridFit
} else {
  $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
}
$font = New-Object System.Drawing.Font($Family, $PixelSize, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
# Detect silent fallback: Font.Name returns the actual family selected by GDI+.
if ($font.Name -ne $Family -and -not ($font.Name -like "*$Family*")) {
  throw "Required font '$Family' is not installed. Actual font: '$($font.Name)'"
}
$fmt = New-Object System.Drawing.StringFormat
$fmt.Alignment = [System.Drawing.StringAlignment]::Center
$fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
$fmt.FormatFlags = [System.Drawing.StringFormatFlags]::NoWrap
$rect = New-Object System.Drawing.RectangleF(0,0,$Width,$Height)
$g.DrawString($Text,$font,[System.Drawing.Brushes]::White,$rect,$fmt)
$bmp.Save($Output,[System.Drawing.Imaging.ImageFormat]::Bmp)
$fmt.Dispose(); $font.Dispose(); $g.Dispose(); $bmp.Dispose()
