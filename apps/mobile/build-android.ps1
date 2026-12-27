# Builds a sideloadable, standalone APK. Signing material stays in this Windows profile.
param(
    [ValidateSet("arm64-v8a", "x86_64", "arm64-v8a,x86_64")]
    [string] $Architectures = "arm64-v8a",
    [switch] $SignOnly
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot/../..").Path
if (!$env:ANDROID_HOME) { $env:ANDROID_HOME = "$root/build/toolchain/android" }
if (!$env:JAVA_HOME) {
    $env:JAVA_HOME = (Get-ChildItem "$root/build/toolchain" -Directory -Filter "jdk17*" | Select-Object -First 1).FullName
}
if (!$env:GRADLE_USER_HOME) { $env:GRADLE_USER_HOME = "$root/build/gradle" }
$env:EXPO_NO_TELEMETRY = "1"
$env:NODE_ENV = "production"
$tools = "$env:ANDROID_HOME/build-tools/36.0.0"
$signer = "$tools/lib/apksigner.jar"
$profilePath = "$env:LOCALAPPDATA/OpenHandrailSigning"
$vault = "$profilePath/companion.p12"
$passPath = "$profilePath/companion.dpapi"
$src = "$PSScriptRoot/android/app/build/outputs/apk/release/app-release.apk"
$dest = "$root/dist/OpenHandrail-Android-$($Architectures.Replace(',', '-')).apk"
function Assert-BuildSuccess {
    if ($LASTEXITCODE -ne 0) { throw "Build step exited with $LASTEXITCODE" }
}
if (!(Test-Path $signer) -or !(Test-Path "$env:JAVA_HOME/bin/keytool.exe")) {
    throw "Set ANDROID_HOME and JAVA_HOME to SDK 36 and JDK 17."
}
Push-Location $PSScriptRoot
try {
    if (!$SignOnly) {
        & npx.cmd --no-install expo prebuild --platform android --no-install
        Assert-BuildSuccess
        Set-Location android
        & .\gradlew.bat :app:assembleRelease "-PreactNativeArchitectures=$Architectures" --max-workers=6 "-Dorg.gradle.jvmargs=-Xmx4608m -XX:MaxMetaspaceSize=1024m" --console=plain
        Assert-BuildSuccess
    }
    if (!(Test-Path -LiteralPath $src)) { throw "No APK found." }
    New-Item -ItemType Directory -Force -Path "$root/dist", $profilePath | Out-Null
    if (!(Test-Path $passPath)) {
        if (Test-Path $vault) { throw "Restore the original signing password." }
        $bytes = New-Object byte[] 32
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $secret = ConvertTo-SecureString ([Convert]::ToBase64String($bytes)) -AsPlainText -Force
        ConvertFrom-SecureString $secret | Set-Content -Encoding ascii -LiteralPath $passPath
    }
    $password = ConvertTo-SecureString (Get-Content $passPath -Raw).Trim()
    $env:HANDRAIL_APK_SECRET = [Net.NetworkCredential]::new("",$password).Password
    if (!(Test-Path $vault)) {
        & "$env:JAVA_HOME/bin/keytool.exe" -genkeypair -keystore $vault -storetype PKCS12 -storepass:env HANDRAIL_APK_SECRET -alias handrail -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=OpenHandrail Local Preview"
        Assert-BuildSuccess
    }
    & "$env:JAVA_HOME/bin/java.exe" -jar $signer sign --ks $vault --ks-key-alias handrail --ks-pass env:HANDRAIL_APK_SECRET --v4-signing-enabled false --out $dest $src
    Assert-BuildSuccess
    & "$env:JAVA_HOME/bin/java.exe" -jar $signer verify --verbose --print-certs $dest
    Assert-BuildSuccess
    & "$tools/zipalign.exe" -c -P 16 4 $dest
    Assert-BuildSuccess
    Get-FileHash $dest
} finally {
    Remove-Item Env:HANDRAIL_APK_SECRET -ErrorAction SilentlyContinue
    Pop-Location
}
