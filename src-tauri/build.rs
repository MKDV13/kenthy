fn main() {
    println!(
        "cargo:rustc-env=KENTHY_TARGET_TRIPLE={}",
        std::env::var("TARGET").expect("Cargo must provide the target triple")
    );
    tauri_build::build()
}
