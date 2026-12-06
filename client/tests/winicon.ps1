# Icons the window really holds, asked through WM_GETICON: sizes and a few sampled colors.
# That is what Windows shows in the window corner, on the taskbar and in Alt + Tab - the DOM knows nothing about them.
#   pwsh -NoProfile -File tests/winicon.ps1 -Port 9333 [-Out <dir>]
# With -Out every icon is also saved as an 8x nearest-neighbour PNG, for eyeballing.
# ASCII only on purpose (same reason as winstate.ps1).
param(
    [int]$Port = 9333,
    [string]$Out = ''
)
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace Wx -Name I -MemberDefinition @'
[DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
'@

# The window is looked up by winstate.ps1 (same rules there). WM_GETICON = 0x007F; 1 = ICON_BIG (taskbar / Alt + Tab), 0 = ICON_SMALL (window corner)
$state = & (Join-Path $PSScriptRoot 'winstate.ps1') -Port $Port | ConvertFrom-Json
$h = [IntPtr]$state.handle
$result = [ordered]@{ dpi = $state.dpi }
foreach ($kind in @(@('big', 1), @('small', 0))) {
    $icon = [Wx.I]::SendMessage($h, 0x007F, [IntPtr]$kind[1], [IntPtr]::Zero)
    if ($icon -eq [IntPtr]::Zero) { $result[$kind[0]] = $null; continue }
    $bmp = [System.Drawing.Icon]::FromHandle($icon).ToBitmap()
    $cx = [math]::Floor($bmp.Width / 2)
    # center: between the robot's eyes (white); top: the middle of the tile's upper part (teal); corner: outside the rounded corner (transparent)
    $sample = { param($x, $y) $c = $bmp.GetPixel($x, $y); @($c.R, $c.G, $c.B, $c.A) }
    $result[$kind[0]] = @{
        width = $bmp.Width; height = $bmp.Height
        center = & $sample $cx ([math]::Floor($bmp.Height / 2)); top = & $sample $cx ([math]::Floor($bmp.Height / 8)); corner = & $sample 0 0
    }
    if ($Out) {
        $big = New-Object System.Drawing.Bitmap(($bmp.Width * 8), ($bmp.Height * 8))
        $g = [System.Drawing.Graphics]::FromImage($big)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
        $g.Clear([System.Drawing.Color]::FromArgb(32, 32, 32))
        $g.DrawImage($bmp, 0, 0, $big.Width, $big.Height)
        $big.Save((Join-Path $Out "winicon-$($kind[0])-x8.png"), [System.Drawing.Imaging.ImageFormat]::Png)
    }
}
ConvertTo-Json -InputObject $result -Compress -Depth 4
