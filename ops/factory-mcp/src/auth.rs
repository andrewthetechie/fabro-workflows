//! C5: every request to `/mcp` carries `Authorization: Bearer <FACTORY_MCP_TOKEN>`.
//! The comparison is constant-time (both sides are hashed, then the digests are
//! compared with `subtle`), and a missing or wrong token gets a 401 with
//! `WWW-Authenticate: Bearer` and an empty body before rmcp sees the request.
//! `/health` is outside this layer.

use axum::extract::{Request, State};
use axum::http::{StatusCode, header};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

/// The digest of the configured token. Holding the digest, not the token, keeps
/// the secret out of anything the layer could print.
#[derive(Clone)]
pub struct TokenDigest([u8; 32]);

impl TokenDigest {
    pub fn new(token: &str) -> Self {
        Self(Sha256::digest(token.as_bytes()).into())
    }

    /// Constant-time check of one `Authorization` header value.
    pub fn matches(&self, header_value: &str) -> bool {
        let Some((scheme, token)) = header_value.split_once(' ') else {
            return false;
        };
        if !scheme.eq_ignore_ascii_case("bearer") {
            return false;
        }
        // Hashing first makes the comparison independent of the presented length.
        let presented: [u8; 32] = Sha256::digest(token.as_bytes()).into();
        bool::from(self.0.ct_eq(&presented))
    }
}

/// The axum layer on `/mcp` (C5). A refusal is 401, `WWW-Authenticate: Bearer`,
/// empty body.
pub async fn require_token(
    State(expected): State<TokenDigest>,
    request: Request,
    next: Next,
) -> Response {
    let authorized = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| expected.matches(value));
    if !authorized {
        return (StatusCode::UNAUTHORIZED, [(header::WWW_AUTHENTICATE, "Bearer")])
            .into_response();
    }
    next.run(request).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_only_the_configured_token() {
        let digest = TokenDigest::new("the-right-token");
        assert!(digest.matches("Bearer the-right-token"));
        assert!(digest.matches("bearer the-right-token"), "the scheme is case-insensitive");
        assert!(!digest.matches("Bearer the-wrong-token"));
        assert!(!digest.matches("Bearer the-right-token-longer"));
        assert!(!digest.matches("the-right-token"), "no scheme");
        assert!(!digest.matches("Basic the-right-token"));
        assert!(!digest.matches(""));
    }
}
