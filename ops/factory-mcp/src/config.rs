//! C7: every setting comes from the environment, parsed once at startup. Secrets
//! arrive through the compose `env_file`, the rest through `environment:` lines.
//! A missing or empty secret fails startup naming the variable, never its value
//! (C5), and `Debug` redacts the three secrets so no log line can carry one.

use std::fmt;

pub const DEFAULT_PORT: u16 = 32281;
pub const DEFAULT_FABRO_URL: &str = "http://10.10.0.32:32276/api/v1";
pub const DEFAULT_SCHEDULER_URL: &str = "http://10.10.0.32:32280";

#[derive(Clone)]
pub struct Config {
    /// `FACTORY_MCP_TOKEN`: the bearer token every `/mcp` request must carry (C5).
    pub token: String,
    /// `FABRO_API_TOKEN`: the fabro server's API token.
    pub fabro_token: String,
    /// `GITHUB_TOKEN`: the GitHub token `list_issues` and `get_precheck` use.
    pub github_token: String,
    /// `FACTORY_MCP_PORT` (default 32281): the one port, `/mcp` and `/health` (C4).
    pub port: u16,
    /// `FACTORY_MCP_READONLY` (default `0`): when true the two writes answer
    /// `read_only` (C7, C10).
    pub read_only: bool,
    /// `FACTORY_MCP_FABRO_URL` (default the host's LAN address, M10).
    pub fabro_url: String,
    /// `FACTORY_MCP_SCHEDULER_URL` (default the host's LAN address, M10).
    pub scheduler_url: String,
}

impl Config {
    /// Parse the process environment. The error names the offending variable and
    /// never its value.
    pub fn from_env() -> Result<Config, String> {
        Self::from_lookup(|name| std::env::var(name).ok())
    }

    /// Parse from a lookup, so tests need no process environment.
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Result<Config, String> {
        let secret = |name: &str| -> Result<String, String> {
            match get(name) {
                Some(value) if !value.is_empty() => Ok(value),
                _ => Err(format!("{name} is not set or is empty")),
            }
        };
        let plain = |name: &str| -> Option<String> {
            get(name).filter(|value| !value.is_empty())
        };
        let port = match plain("FACTORY_MCP_PORT") {
            None => DEFAULT_PORT,
            Some(value) => value
                .parse::<u16>()
                .map_err(|_| format!("FACTORY_MCP_PORT must be a port number (got '{value}')"))?,
        };
        let read_only = match plain("FACTORY_MCP_READONLY").as_deref() {
            None | Some("0") => false,
            Some("1") => true,
            Some(value) => {
                return Err(format!("FACTORY_MCP_READONLY must be 0 or 1 (got '{value}')"));
            }
        };
        Ok(Config {
            token: secret("FACTORY_MCP_TOKEN")?,
            fabro_token: secret("FABRO_API_TOKEN")?,
            github_token: secret("GITHUB_TOKEN")?,
            port,
            read_only,
            fabro_url: plain("FACTORY_MCP_FABRO_URL")
                .unwrap_or_else(|| DEFAULT_FABRO_URL.to_string()),
            scheduler_url: plain("FACTORY_MCP_SCHEDULER_URL")
                .unwrap_or_else(|| DEFAULT_SCHEDULER_URL.to_string()),
        })
    }
}

impl fmt::Debug for Config {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Config")
            .field("token", &"<redacted>")
            .field("fabro_token", &"<redacted>")
            .field("github_token", &"<redacted>")
            .field("port", &self.port)
            .field("read_only", &self.read_only)
            .field("fabro_url", &self.fabro_url)
            .field("scheduler_url", &self.scheduler_url)
            .finish()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lookup(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> + use<> {
        let map: std::collections::HashMap<String, String> = pairs
            .iter()
            .map(|(k, v)| ((*k).to_string(), (*v).to_string()))
            .collect();
        move |name| map.get(name).cloned()
    }

    const SECRETS: &[(&str, &str)] = &[
        ("FACTORY_MCP_TOKEN", "the-mcp-token"),
        ("FABRO_API_TOKEN", "the-fabro-token"),
        ("GITHUB_TOKEN", "the-github-token"),
    ];

    #[test]
    fn defaults() {
        let config = Config::from_lookup(lookup(SECRETS)).expect("valid");
        assert_eq!(config.port, DEFAULT_PORT);
        assert!(!config.read_only);
        assert_eq!(config.fabro_url, DEFAULT_FABRO_URL);
        assert_eq!(config.scheduler_url, DEFAULT_SCHEDULER_URL);
    }

    #[test]
    fn each_missing_secret_is_named_never_valued() {
        for missing in ["FACTORY_MCP_TOKEN", "FABRO_API_TOKEN", "GITHUB_TOKEN"] {
            let pairs: Vec<(&str, &str)> =
                SECRETS.iter().copied().filter(|(k, _)| *k != missing).collect();
            let error = Config::from_lookup(lookup(&pairs)).expect_err("must fail");
            assert!(error.contains(missing), "{error} names {missing}");
            for (_, value) in pairs {
                assert!(!error.contains(value), "{error} carries no value");
            }
        }
    }

    #[test]
    fn an_empty_secret_fails() {
        let mut pairs = SECRETS.to_vec();
        pairs[0].1 = "";
        let error = Config::from_lookup(lookup(&pairs)).expect_err("must fail");
        assert!(error.contains("FACTORY_MCP_TOKEN"), "{error}");
    }

    #[test]
    fn read_only_accepts_only_zero_and_one() {
        for (value, expected) in [("0", false), ("1", true)] {
            let mut pairs = SECRETS.to_vec();
            pairs.push(("FACTORY_MCP_READONLY", value));
            let config = Config::from_lookup(lookup(&pairs)).expect("valid");
            assert_eq!(config.read_only, expected);
        }
        let mut pairs = SECRETS.to_vec();
        pairs.push(("FACTORY_MCP_READONLY", "yes"));
        let error = Config::from_lookup(lookup(&pairs)).expect_err("must fail");
        assert!(error.contains("FACTORY_MCP_READONLY"), "{error}");
    }

    #[test]
    fn debug_redacts_the_secrets() {
        let config = Config::from_lookup(lookup(SECRETS)).expect("valid");
        let debug = format!("{config:?}");
        assert!(debug.contains("<redacted>"));
        for (_, value) in SECRETS {
            assert!(!debug.contains(value), "{debug} carries no secret");
        }
    }
}
