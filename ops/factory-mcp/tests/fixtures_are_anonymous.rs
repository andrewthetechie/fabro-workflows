//! C13: no fixture may carry a target-repository name, a token shape or a
//! webhook URL. The repository names come from `ops/scheduler/repos.toml`,
//! checked on the part after `/`, case-insensitively.

use std::path::{Path, PathBuf};

#[derive(serde::Deserialize)]
struct Repos {
    repo: Vec<Repo>,
}

#[derive(serde::Deserialize)]
struct Repo {
    name: String,
}

fn collect(dir: &Path, files: &mut Vec<PathBuf>) {
    for entry in std::fs::read_dir(dir).expect("read fixtures dir") {
        let path = entry.expect("dir entry").path();
        if path.is_dir() {
            collect(&path, files);
        } else {
            files.push(path);
        }
    }
}

#[test]
fn fixtures_are_anonymous() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repos_path = manifest.join("../scheduler/repos.toml");
    let repos: Repos = toml::from_str(&std::fs::read_to_string(&repos_path).expect("repos.toml"))
        .expect("parse repos.toml");
    let names: Vec<String> = repos
        .repo
        .iter()
        .map(|repo| repo.name.rsplit('/').next().expect("name after /").to_lowercase())
        .collect();
    assert!(!names.is_empty(), "repos.toml lists the target repositories");

    let mut files = Vec::new();
    collect(&manifest.join("tests/fixtures"), &mut files);
    assert!(!files.is_empty(), "task 01's fixtures exist");

    for file in &files {
        let text = std::fs::read_to_string(file).expect("read fixture");
        let lower = text.to_lowercase();
        for name in &names {
            assert!(
                !lower.contains(name),
                "{} names a target repository ({name})",
                file.display()
            );
        }
        for needle in ["ghp_", "github_pat_", "gho_", "Bearer ", "discord.com/api/webhooks"] {
            assert!(!text.contains(needle), "{} contains {needle}", file.display());
        }
    }
}
