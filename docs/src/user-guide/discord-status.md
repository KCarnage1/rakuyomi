# Discord Status

Rakuyomi can show what you are reading as your Discord status, for example
"Reading Frieren · Ch. 42".

E-readers cannot run Discord, so a small relay script runs on a computer that
has the Discord desktop app open. Rakuyomi sends "now reading" updates to it
over Wi-Fi, and the relay passes them to Discord.

Your status only updates while that computer is on, Discord is open, and the
relay is running. The status clears itself after 15 minutes without updates,
for example when the e-reader goes to sleep.

## Setup

1. **Run the relay** on the computer with Discord. It needs Python 3 and
   nothing else. The script is `tools/discord-presence/relay.py` in this
   repository:

   ```sh
   python3 relay.py
   ```

   It prints the address to use, such as `http://192.168.1.20:6473`.
2. **Point Rakuyomi at it.** In Rakuyomi, open **Settings**, then under
   **Network** set **Discord status relay** to that address.
3. Open a chapter. Your Discord status should change within a few seconds.

Leave the field empty to turn the feature off.

The relay uses the official Rakuyomi Discord application by default. To use
your own, create one at <https://discord.com/developers/applications>, upload
`tools/discord-presence/logo.png` under **Rich Presence > Art Assets** with the
name `logo`, and start the relay with `--client-id YOUR_APPLICATION_ID`.

## Troubleshooting

- **"Discord desktop app not found"**: Discord must be running on the same
  computer as the relay. The browser version of Discord does not work.
- **Nothing happens**: open the relay address in a browser on your phone or
  e-reader's network. It should say "Rakuyomi Discord relay is running". If
  not, your firewall may be blocking port 6473.
- **Status shows the wrong activity**: in Discord, check that
  **Settings > Activity Privacy > Share your detected activities** is on.

The relay accepts updates from any device on your network, so on shared Wi-Fi
someone else could change the status text. Stop the relay when you are not
on your home network.
