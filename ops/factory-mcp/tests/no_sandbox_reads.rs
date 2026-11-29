//! Task 06 step 5 — issue #83's acceptance criterion 15 in code: the crate
//! never reads a run's sandbox. `GET /runs/{id}/sandbox/file` restarts the
//! sandbox of a terminal run and leaks the container
//! (`docs/agents/invariants-host.md`), so the route may not appear anywhere in
//! `src/`.

use std::path::{Path, PathBuf};

fn collect(dir: &Path, files: &mut Vec<PathBuf>) {
    for entry in std::fs::read_dir(dir).expect("read src dir") {
        let path = entry.expect("dir entry").path();
        if path.is_dir() {
            collect(&path, files);
        } else {
            files.push(path);
        }
    }
}

#[test]
fn nothing_in_src_names_the_sandbox_file_route() {
    let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    collect(&src, &mut files);
    assert!(!files.is_empty(), "the crate has sources");
    for file in &files {
        let text = std::fs::read_to_string(file).expect("read source");
        assert!(
            !text.contains("sandbox/file"),
            "{} names the sandbox file route; nothing may read a run's sandbox",
            file.display()
        );
    }
}
