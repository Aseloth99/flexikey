//! Compatibility probe against FlexiKey 1.x (used by a Python script during development).
//! compat roundtrip <in> <out> | compat lockname <path> | compat protect <text> | compat unprotect <token>
fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("roundtrip") => {
            let data = std::fs::read(&args[2]).unwrap();
            let (s, report) = fk_core::config::Settings::parse(&data, &fk_core::config::NoCodec).unwrap();
            eprintln!("hotkeys={} expansions={} invalid={} locked={}", s.hotkeys.len(), s.expansions.len(), report.invalid.len(), report.locked);
            std::fs::write(&args[3], s.to_bytes(&fk_core::config::NoCodec, false).unwrap()).unwrap();
        }
        Some("lockname") => println!("{}", fk_win::settings_io::lock_name(std::path::Path::new(&args[2]))),
        Some("protect") => println!("{}", fk_win::dpapi::protect(&args[2]).unwrap()),
        Some("unprotect") => println!("{}", fk_win::dpapi::unprotect(&args[2]).unwrap_or_else(|| "<none>".into())),
        _ => eprintln!("usage"),
    }
}
