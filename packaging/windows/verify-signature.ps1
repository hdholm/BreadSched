# Require a file to carry a valid, timestamped signature from the expected publisher.
#
# The release workflow runs this on the installer SignPath returns, before anything
# runs or publishes it. The publisher is compared by the certificate's common name,
# never its thumbprint, which changes whenever the certificate is renewed. A signature
# without a timestamp is refused: it would stop being valid when the certificate
# expires. CI checks that it accepts a signed program and refuses an unsigned
# installer and another publisher. Usage:
#   pwsh packaging/windows/verify-signature.ps1 BreadSched-<version>-setup.exe "SignPath Foundation"
param(
    [Parameter(Mandatory = $true)][string]$File,
    [Parameter(Mandatory = $true)][string]$Publisher
)

$ErrorActionPreference = "Stop"
$File = (Resolve-Path $File).Path
$name = Split-Path -Leaf $File
$signature = Get-AuthenticodeSignature -LiteralPath $File
if ($signature.Status -ne "Valid") {
    throw "$name has no valid signature: $($signature.Status) ($($signature.StatusMessage))"
}
$signer = $signature.SignerCertificate.GetNameInfo("SimpleName", $false)
if ($signer -ne $Publisher) { throw "$name is signed by '$signer', expected '$Publisher'" }
if (-not $signature.TimeStamperCertificate) { throw "$name's signature has no timestamp" }
Write-Host "$name is signed by $signer and timestamped"
