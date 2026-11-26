# Dot-source this (. .\tools\env.ps1) to put the Rust + zig cross-compile tools on PATH in the current shell.
$env:CARGO_HOME  = "$env:USERPROFILE\scoop\persist\rustup\.cargo"
$env:RUSTUP_HOME = "$env:USERPROFILE\scoop\persist\rustup\.rustup"
$env:PATH = "$env:CARGO_HOME\bin;$env:USERPROFILE\scoop\shims;$env:USERPROFILE\.local\bin;$env:PATH"
