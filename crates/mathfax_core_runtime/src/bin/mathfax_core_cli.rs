//! JSON-over-stdio front end: `mathfax_core_cli <command>` with the request on stdin.

use std::io::Read;

fn main() {
    let command = std::env::args().nth(1).unwrap_or_default();
    if command == "--version" {
        println!("mathfax_core_cli {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let mut input = String::new();
    let result = std::io::stdin()
        .take(8 << 20)
        .read_to_string(&mut input)
        .map_err(|e| e.to_string())
        .and_then(|_| serde_json::from_str(&input).map_err(|e| e.to_string()))
        .and_then(|req| mathfax_core_runtime::handle(&command, &req));
    match result {
        Ok(value) => println!("{value}"),
        Err(e) => {
            eprintln!("error: {e}");
            std::process::exit(1);
        }
    }
}
