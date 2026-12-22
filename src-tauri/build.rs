fn main() {
    println!(
        "cargo:rustc-env=KENTHY_TARGET_TRIPLE={}",
        std::env::var("TARGET").expect("Cargo must provide the target triple")
    );
    for path in [
        "tauri.conf.json",
        "icons/icon.ico",
        "icons/32x32.png",
        "icons/128x128.png",
        "icons/128x128@2x.png",
        "icons/icon.png",
    ] {
        println!("cargo:rerun-if-changed={path}");
    }
    tauri_build::build()
}
