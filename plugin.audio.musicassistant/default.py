import json
import sys
import threading
import time
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

import mdns
import nowplaying
import wsclient


ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1])
LOGO_PATH = "special://home/addons/plugin.audio.musicassistant/resources/music-assistant-logo.png"
SERVICE_TYPE = "_mass._tcp.local"
DEFAULT_PORT = 8095
REPEAT_MODES = ("off", "one", "all")
AUTH_ERROR_CODES = (20, 23)
PLAYER_COMMANDS = {
    "previous": ("playlist", "index", "-1"),
    "next": ("playlist", "index", "+1"),
    "play": ("play",),
    "pause": ("pause", "1"),
    "volumeup": ("mixer", "volume", "+5"),
    "volumedown": ("mixer", "volume", "-5"),
}


class MusicAssistantError(RuntimeError):
    def __init__(self, code, details):
        super().__init__(details)
        self.code = code


class AuthenticationError(ValueError):
    pass


def server_label(server):
    for entry in server["txt"]:
        if entry.startswith("name="):
            return entry[len("name="):].replace("\\ ", " ")
    return server["host"]


def as_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class MusicAssistantClient:
    def __init__(self):
        self.username = ADDON.getSetting("username").strip()
        self.password = ADDON.getSetting("password")
        if not self.username or not self.password:
            raise ValueError("Enter the Music Assistant username and password in the add-on settings.")
        self.lock = threading.Lock()
        self.ws = None
        self.message_counter = 0
        self.auth_header = None
        self.library_name = ""

        host, port = self.find_server()
        self.base_url = "http://{}:{}".format(host, port)
        self.url = "ws://{}:{}/ws".format(host, port)

        players = [
            player for player in (self.call("players/all") or [])
            if isinstance(player, dict) and player.get("player_id")
        ]
        self.player_id = ADDON.getSetting("player_id").strip()
        selected = next((p for p in players if p["player_id"] == self.player_id), None)
        if selected is None:
            selected = self.select_player(players)
            self.player_id = selected["player_id"]
            ADDON.setSetting("player_id", self.player_id)
        self.player_name = str(selected.get("display_name") or self.player_id)

    def find_server(self):
        if ADDON.getSetting("auto_discover").strip().lower() != "false":
            servers = mdns.browse(SERVICE_TYPE, timeout=3.0)
            if len(servers) == 1:
                return servers[0]["host"], servers[0]["port"]
            if len(servers) > 1:
                labels = ["{} ({})".format(server_label(s), s["host"]) for s in servers]
                selected = xbmcgui.Dialog().select("Select Music Assistant server", labels)
                if selected < 0:
                    raise ValueError("No Music Assistant server was selected.")
                return servers[selected]["host"], servers[selected]["port"]
        host = ADDON.getSetting("server_host").strip()
        if not host:
            raise RuntimeError(
                "No Music Assistant server was found. Check that Kodi and the server "
                "are on the same network, or set the server host manually."
            )
        port = as_int(ADDON.getSetting("server_port").strip(), DEFAULT_PORT)
        if ":" in host and not host.startswith("["):
            host = "[" + host + "]"
        return host, port

    def select_player(self, players):
        if not players:
            raise RuntimeError("No players are available on the Music Assistant server.")
        if len(players) == 1:
            return players[0]
        labels = [str(p.get("display_name") or p["player_id"]) for p in players]
        selected = xbmcgui.Dialog().select("Select Music Assistant player", labels)
        if selected < 0:
            raise ValueError("No Music Assistant player was selected.")
        return players[selected]

    def connect(self):
        self.drop()
        ws = wsclient.WebSocket(self.url, timeout=10)
        hello = json.loads(ws.recv_text())
        self.library_name = str(hello.get("name") or "").strip()
        self.ws = ws
        login = self.raw_call("auth/login", {"username": self.username, "password": self.password})
        if not isinstance(login, dict) or not login.get("success"):
            self.drop()
            raise AuthenticationError("Music Assistant rejected the username or password.")
        self.raw_call("auth", {"token": login["access_token"]})

    def drop(self):
        if self.ws is not None:
            self.ws.close()
            self.ws = None

    def raw_call(self, command, args=None):
        self.message_counter += 1
        message_id = str(self.message_counter)
        self.ws.send_text(json.dumps({"message_id": message_id, "command": command, "args": args or {}}))
        while True:
            message = json.loads(self.ws.recv_text())
            if str(message.get("message_id")) == message_id:
                break
        if "error_code" in message:
            raise MusicAssistantError(
                message["error_code"], message.get("details") or "Music Assistant returned an error."
            )
        return message.get("result")

    def call(self, command, args=None):
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.ws is None:
                        self.connect()
                    return self.raw_call(command, args)
                except AuthenticationError:
                    raise
                except MusicAssistantError as exc:
                    if exc.code in AUTH_ERROR_CODES and attempt == 1:
                        self.drop()
                        continue
                    raise
                except (wsclient.WebSocketError, OSError, ValueError) as exc:
                    self.drop()
                    if attempt == 2:
                        raise RuntimeError("Could not reach Music Assistant: {}.".format(exc)) from exc
        raise RuntimeError("Could not reach Music Assistant.")

    def status(self, start=0, count=nowplaying.PLAYLIST_PAGE_SIZE):
        queue = self.call("player_queues/get", {"queue_id": self.player_id}) or {}
        items = self.call(
            "player_queues/items",
            {"queue_id": self.player_id, "limit": count, "offset": start},
        ) or []
        state = queue.get("state")
        elapsed = float(queue.get("elapsed_time") or 0)
        if state == "playing" and queue.get("elapsed_time_last_updated"):
            elapsed += max(0.0, time.time() - float(queue["elapsed_time_last_updated"]))
        current = queue.get("current_item") or {}
        total = as_int(queue.get("items"), 0)
        repeat = queue.get("repeat_mode")
        return {
            "playlist_loop": [self.track(item) for item in items if isinstance(item, dict)],
            "_playlist_start": start,
            "playlist_cur_index": as_int(queue.get("current_index"), -1),
            "playlist_tracks": total,
            "playlist_timestamp": "{}:{}".format(total, current.get("queue_item_id", "")),
            "playlist_name": "",
            "mode": {"playing": "play", "paused": "pause"}.get(state, "stop"),
            "time": elapsed,
            "duration": float(current.get("duration") or 0),
            "playlist repeat": REPEAT_MODES.index(repeat) if repeat in REPEAT_MODES else 0,
            "playlist shuffle": 1 if queue.get("shuffle_enabled") else 0,
        }

    def track(self, item):
        media = item.get("media_item") or {}
        artists = [a.get("name") for a in media.get("artists") or [] if a.get("name")]
        album = media.get("album") or {}
        image = item.get("image") or {}
        if not image.get("path"):
            images = (media.get("metadata") or {}).get("images") or []
            image = images[0] if images else {}
        return {
            "title": media.get("name") or item.get("name") or "",
            "artist": ", ".join(artists),
            "album": album.get("name") or "",
            "duration": float(item.get("duration") or 0),
            "artwork_url": image.get("path") or "",
        }

    def playlist_duration(self, count):
        total = 0.0
        fetched = 0
        while fetched < count:
            items = self.call(
                "player_queues/items",
                {"queue_id": self.player_id, "limit": nowplaying.PLAYLIST_PAGE_SIZE, "offset": fetched},
            ) or []
            if not items:
                break
            total += sum(float(item.get("duration") or 0) for item in items if isinstance(item, dict))
            fetched += len(items)
        if fetched != count:
            raise RuntimeError(
                "Music Assistant returned {} of {} playlist tracks for total time.".format(fetched, count)
            )
        return total

    def volume(self):
        player = self.call("players/get", {"player_id": self.player_id}) or {}
        value = player.get("volume_level")
        if value is None:
            raise RuntimeError("Music Assistant did not return a volume.")
        return max(0, min(100, int(round(float(value)))))

    def artwork_url(self, track):
        url = track.get("artwork_url") or ""
        if not url or url.startswith(("http://", "https://")):
            return url
        return urllib.parse.urljoin(self.base_url, url)

    def command(self, *parts):
        queue = {"queue_id": self.player_id}
        if parts == ("play",):
            self.call("player_queues/play", queue)
        elif parts == ("pause", "1"):
            self.call("player_queues/pause", queue)
        elif parts[:2] == ("playlist", "index"):
            if parts[2] == "+1":
                self.call("player_queues/next", queue)
            elif parts[2] == "-1":
                self.call("player_queues/previous", queue)
            else:
                self.call("player_queues/play_index", dict(queue, index=int(parts[2])))
        elif parts[:2] == ("playlist", "repeat"):
            self.call("player_queues/repeat", dict(queue, repeat_mode=REPEAT_MODES[int(parts[2])]))
        elif parts[:2] == ("playlist", "shuffle"):
            self.call("player_queues/shuffle", dict(queue, shuffle_enabled=bool(int(parts[2]))))
        elif parts[:2] == ("mixer", "volume"):
            level = max(0, min(100, self.volume() + int(parts[2])))
            self.call("players/cmd/volume_set", {"player_id": self.player_id, "volume_level": level})
        else:
            raise ValueError("Unknown Music Assistant command.")


def main():
    query = urllib.parse.parse_qs(sys.argv[2].lstrip("?")) if len(sys.argv) > 2 else {}
    action = query.get("action", [""])[0]
    if action:
        try:
            if action not in PLAYER_COMMANDS:
                raise ValueError("Unknown Music Assistant action: {}.".format(action))
            MusicAssistantClient().command(*PLAYER_COMMANDS[action])
        except (RuntimeError, ValueError) as exc:
            xbmcgui.Dialog().notification(
                "Music Assistant", str(exc), xbmcgui.NOTIFICATION_ERROR
            )
        return

    xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
    nowplaying.run_player(MusicAssistantClient, LOGO_PATH, "Music Assistant")


if __name__ == "__main__":
    main()
