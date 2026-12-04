# Kodi Lyrion

Control music playback from Kodi with a full-screen now-playing screen. Two
add-ons share the same interface:

- **Lyrion** (`plugin.audio.lyrion`) controls a Lyrion Music Server (formerly
  Logitech Media Server) player.
- **Music Assistant** (`plugin.audio.musicassistant`) controls a Music Assistant
  player. The server is found on the local network automatically.

The screen shows the playing track and album art, playback position, and a
playlist you can browse and play from. Use the on-screen, keyboard, or remote
controls for previous, next, play/pause, repeat, and shuffle.

The shared screen, artwork and colour handling live in `script.lyrion.common`,
which both add-ons depend on.

## Install

1. Download the latest ZIPs from the
   [GitHub Releases](https://github.com/itsonlyaudio/Kodi-Lyrion-Control/releases/latest)
   page: `script.lyrion.common-*-kodi21.zip` and the ZIP for each add-on you use.
2. In Kodi, choose **Add-ons → Install from zip file** and select each ZIP. Install
   `script.lyrion.common` first.
3. Open **Lyrion** or **Music Assistant** from your add-ons.
   - Lyrion: if discovery does not find your server, enter its address in the
     add-on settings.
   - Music Assistant: enter the username and password of a Music Assistant user
     in the add-on settings. If discovery does not find your server, enter its
     address there too.
