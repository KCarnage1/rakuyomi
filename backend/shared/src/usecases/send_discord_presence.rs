use std::time::Duration;

use serde::{Deserialize, Serialize};

/// What the reader is doing, as sent to the Discord presence relay.
/// `None` for `manga` clears the Discord status.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq)]
pub struct DiscordPresence {
    pub manga: Option<String>,
    pub chapter: Option<String>,
    pub source: Option<String>,
    pub cover_url: Option<String>,
}

/// Posts the presence to `{relay_url}/presence` in the background, so the
/// reader never waits on the relay. Failures (relay off, PC asleep) are only logged.
pub fn send_discord_presence(relay_url: &str, presence: DiscordPresence) {
    let url = format!("{}/presence", relay_url.trim_end_matches('/'));

    tokio::spawn(async move {
        // LAN-only target: skip the user's global proxy, which could not reach it.
        let result = async {
            crate::tls::client_builder()
                .no_proxy()
                .timeout(Duration::from_secs(5))
                .build()?
                .post(&url)
                .json(&presence)
                .send()
                .await?
                .error_for_status()?;
            anyhow::Ok(())
        }
        .await;

        if let Err(e) = result {
            log::warn!("discord presence relay at {url} failed: {e}");
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[tokio::test]
    async fn posts_presence_json_to_relay() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();

        send_discord_presence(
            &format!("http://{addr}/"),
            DiscordPresence {
                manga: Some("Frieren".into()),
                chapter: Some("Ch. 42".into()),
                ..Default::default()
            },
        );

        let (mut socket, _) =
            tokio::time::timeout(Duration::from_secs(10), listener.accept())
                .await
                .expect("relay was never contacted")
                .unwrap();
        let mut request = Vec::new();
        let mut buf = [0u8; 4096];
        while !String::from_utf8_lossy(&request).contains("\"Ch. 42\"") {
            let n = socket.read(&mut buf).await.unwrap();
            assert!(n > 0, "connection closed early");
            request.extend_from_slice(&buf[..n]);
        }
        socket
            .write_all(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
            .await
            .unwrap();

        let request = String::from_utf8_lossy(&request);
        assert!(request.starts_with("POST /presence "));
        assert!(request.contains("\"manga\":\"Frieren\""));
    }
}
