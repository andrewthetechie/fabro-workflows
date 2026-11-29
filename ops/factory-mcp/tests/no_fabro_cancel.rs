//! Task 09 step 2 — `cancel_run` reaches the scheduler only (C10 step 3: "It
//! never calls fabro's cancel"). Fabro's cancel is the `/cancel` path on the
//! fabro base URL (a run path plus `/cancel`); the scheduler's is
//! `/api/pools/{pool}/cancel`. So every `/cancel` in `src/` must belong to
//! the pools route, and any other one fails here.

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
fn the_only_cancel_in_src_is_the_schedulers_pool_cancel() {
    let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    collect(&src, &mut files);
    assert!(!files.is_empty(), "the crate has sources");
    let mut found = 0usize;
    for file in &files {
        let text = std::fs::read_to_string(file).expect("read source");
        for (index, _) in text.match_indices("/cancel") {
            found += 1;
            // The 64 characters before the match (char-safe: comments carry
            // em-dashes) must name the pools route.
            let before: String = text[..index]
                .chars()
                .rev()
                .take(64)
                .collect::<Vec<char>>()
                .into_iter()
                .rev()
                .collect();
            assert!(
                before.contains("/api/pools/"),
                "{} names a /cancel that is not the scheduler's pool cancel; \
                 cancel_run never calls fabro's cancel (C10 step 3): …{before}/cancel",
                file.display()
            );
        }
    }
    assert!(found > 0, "the scheduler's pool-cancel route is in src/");
}
