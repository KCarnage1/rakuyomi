use std::sync::OnceLock;
use std::time::Duration;

use tokio::sync::mpsc;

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

/// Queues the presence for `{relay_url}/presence`, so the reader never waits on
/// the relay. Updates are sent one at a time in order, so a late "clear" cannot
/// overwrite a newer "now reading". A key in the URL (`http://KEY@host:port`) is
/// sent as HTTP basic auth. Failures (relay off, PC asleep) are only logged.
pub fn send_discord_presence(relay_url: &str, presence: DiscordPresence) {
    static QUEUE: OnceLock<mpsc::UnboundedSender<(String, DiscordPresence)>> = OnceLock::new();

    let queue = QUEUE.get_or_init(|| {
        let (sender, mut receiver) = mpsc::unbounded_channel::<(String, DiscordPresence)>();
        tokio::spawn(async move {
            while let Some((url, presence)) = receiver.recv().await {
                if let Err(e) = post(&url, &presence).await {
                    log::warn!("discord presence relay failed: {e}");
                }
            }
        });
        sender
    });

    let url = format!("{}/presence", relay_url.trim_end_matches('/'));
    let _ = queue.send((url, presence));
}

async fn post(url: &str, presence: &DiscordPresence) -> anyhow::Result<()> {
    // LAN-only target: skip the user's global proxy, which could not reach it.
    crate::tls::client_builder()
        .no_proxy()
        .timeout(Duration::from_secs(5))
        .build()?
        .post(url)
        .json(presence)
        .send()
        .await
        .and_then(|response| response.error_for_status())
        // the URL holds the relay key, keep it out of the logs
        .map_err(|e| e.without_url())?;
    Ok(())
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
            &format!("http://secret@{addr}/"),
            DiscordPresence {
                manga: Some("Frieren".into()),
                chapter: Some("Ch. 42".into()),
                ..Default::default()
            },
        );

        let (mut socket, _) = tokio::time::timeout(Duration::from_secs(10), listener.accept())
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
        // "secret:" in base64
        assert!(request
            .to_lowercase()
            .contains("authorization: basic c2vjcmv0og=="));
    }
}
