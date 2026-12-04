import base64
import json
import math
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

import nowplaying


ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1])
LOGO_PATH = "special://home/addons/plugin.audio.lyrion/resources/lyrion-logo.png"
PLAYER_COMMANDS = {
    "previous": ("playlist", "index", "-1"),
    "next": ("playlist", "index", "+1"),
    "play": ("play",),
    "pause": ("pause", "1"),
    "volumeup": ("mixer", "volume", "+5"),
    "volumedown": ("mixer", "volume", "-5"),
}


def parse_discovery_response(packet, address):
    if not packet.startswith(b"E"):
        return None

    fields = {}
    offset = 1
    while offset < len(packet):
        if len(packet) - offset < 5:
            return None
        key = packet[offset:offset + 4].decode("ascii", errors="ignore")
        value_length = packet[offset + 4]
        offset += 5
        if len(packet) - offset < value_length:
            return None
        try:
            fields[key] = packet[offset:offset + value_length].decode("utf-8")
        except UnicodeDecodeError:
            return None
        offset += value_length

    name = fields.get("NAME", "").strip()
    try:
        port = int(fields.get("JSON", "9000"))
    except ValueError:
        return None
    if not name or not 1 <= port <= 65535:
        return None
    return {"name": name, "host": address, "port": port}


def discover_servers(timeout=2.0):
    request_packet = b"eIPAD\0NAME\0JSON\0UUID\0VERS\0"
    servers = {}
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        sock.settimeout(0.25)
        sock.sendto(request_packet, ("255.255.255.255", 3483))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock.settimeout(min(0.25, remaining))
            try:
                packet, source = sock.recvfrom(4096)
            except socket.timeout:
                continue
            server = parse_discovery_response(packet, source[0])
            if server:
                servers[(server["host"], server["port"])] = server
    except OSError as exc:
        raise RuntimeError("Lyrion network discovery failed: {}.".format(exc)) from exc
    finally:
        if sock is not None:
            sock.close()
    return list(servers.values())


class LyrionClient:
    def __init__(self):
        configured_host = ADDON.getSetting("server_host").strip()
        port_value = ADDON.getSetting("server_port").strip()
        self.player_id = ADDON.getSetting("player_id").strip()
        username = ADDON.getSetting("username")
        password = ADDON.getSetting("password")

        # Kodi can return an empty value for an unset integer preference.
        port_value = port_value or "9000"
        try:
            port = int(port_value)
        except ValueError as exc:
            raise ValueError("The Lyrion server port must be a number.") from exc
        if not 1 <= port <= 65535:
            raise ValueError("The Lyrion server port must be between 1 and 65535.")

        auto_discover_setting = ADDON.getSetting("auto_discover").strip().lower()
        auto_discover = auto_discover_setting != "false"
        if auto_discover:
            servers = discover_servers()
            if len(servers) == 1:
                host, port = servers[0]["host"], servers[0]["port"]
                xbmc.log(
                    "Lyrion: discovered {} at {}:{}".format(
                        servers[0]["name"], host, port
                    ),
                    xbmc.LOGINFO,
                )
            elif len(servers) > 1:
                labels = [
                    "{} ({})".format(server["name"], server["host"])
                    for server in servers
                ]
                selected = xbmcgui.Dialog().select("Select Lyrion server", labels)
                if selected < 0:
                    raise ValueError("No Lyrion server was selected.")
                host, port = servers[selected]["host"], servers[selected]["port"]
            elif configured_host:
                host = configured_host
                xbmc.log(
                    "Lyrion: no servers discovered; using configured host {}.".format(host),
                    xbmc.LOGWARNING,
                )
            else:
                raise RuntimeError(
                    "No Lyrion server was discovered. Check that Kodi and the server "
                    "are on the same network, or set the server host manually."
                )
        else:
            host = configured_host

        if not host or "/" in host or "://" in host:
            raise ValueError(
                "Enter a server host name or IP address, or enable automatic discovery."
            )
        if ":" in host and not host.startswith("["):
            host = "[" + host + "]"
        self.base_url = "http://{}:{}".format(host, port)
        self.endpoint = self.base_url + "/jsonrpc.js"
        self.auth_header = None
        if username:
            token = base64.b64encode(
                "{}:{}".format(username, password).encode("utf-8")
            ).decode("ascii")
            self.auth_header = "Basic " + token

        self.player_name = self.player_id
        if not self.player_id:
            self.player_id, self.player_name = self.select_player()
        else:
            try:
                self.player_name = self.find_player_name(self.player_id) or self.player_id
            except RuntimeError as exc:
                xbmc.log(
                    "Lyrion: could not resolve selected player name: {}".format(exc),
                    xbmc.LOGWARNING,
                )
        self.library_name = ""
        try:
            library = self.request(["pref", "libraryname", "?"])
            if isinstance(library, dict):
                self.library_name = str(library.get("_p2") or "").strip()
        except RuntimeError as exc:
            xbmc.log(
                "Lyrion: could not read the music library name: {}".format(exc),
                xbmc.LOGWARNING,
            )

    def request(self, command, player_id=None):
        payload = {
            "id": 1,
            "method": "slim.request",
            "params": [
                self.player_id if player_id is None else player_id,
                command,
            ],
        }
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.auth_header:
            request.add_header("Authorization", self.auth_header)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError("Lyrion server returned HTTP {}.".format(exc.code)) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError("Could not connect to the Lyrion server: {}.".format(exc)) from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("The Lyrion server returned an invalid JSON response.") from exc

        if not isinstance(result, dict):
            raise RuntimeError("The Lyrion server returned an invalid JSON response.")
        if "error" in result:
            raise RuntimeError("Lyrion server error: {}.".format(result["error"]))
        return result.get("result", {})

    def get_players(self):
        result = self.request(
            ["players", "0", "50", "playerid", "name", "model"],
            player_id="",
        )
        players = result.get("players_loop", []) if isinstance(result, dict) else []
        if isinstance(players, dict):
            players = list(players.values())
        if not isinstance(players, list):
            players = []
        players = [
            player for player in players
            if isinstance(player, dict)
            and (player.get("playerid") or player.get("id"))
        ]
        return players

    def find_player_name(self, player_id):
        for player in self.get_players():
            candidate_id = str(player.get("playerid") or player.get("id"))
            if candidate_id.lower() == player_id.lower():
                return str(player.get("name") or player_id)
        return ""

    def select_player(self):
        players = self.get_players()
        if not players:
            raise RuntimeError(
                "No players were returned by the Lyrion server. Check that a "
                "player is connected, or enter its MAC address in the add-on settings."
            )

        if len(players) == 1:
            selected = 0
        else:
            labels = [
                "{} ({})".format(
                    player.get("name") or "Unnamed player",
                    player.get("playerid") or player.get("id"),
                )
                for player in players
            ]
            selected = xbmcgui.Dialog().select("Select Lyrion player", labels)
            if selected < 0:
                raise ValueError("No Lyrion player was selected.")

        player_id = str(
            players[selected].get("playerid") or players[selected].get("id")
        )
        ADDON.setSetting("player_id", player_id)
        return player_id, str(players[selected].get("name") or player_id)

    def status(self, start=0, count=nowplaying.PLAYLIST_PAGE_SIZE):
        result = self.request([
            "status",
            str(start),
            str(count),
            "tags:cgaldyrtK",
        ])
        if isinstance(result, dict):
            result["_playlist_start"] = start
        return result

    def playlist_duration(self, count):
        result = self.request(["status", "0", str(count), "tags:d"])
        tracks = nowplaying.get_playlist(result)
        if len(tracks) != count:
            raise RuntimeError(
                "The Lyrion server returned {} of {} playlist tracks for total time."
                .format(len(tracks), count)
            )
        total_duration = 0.0
        for index, track in enumerate(tracks):
            try:
                duration = float(track["duration"])
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise RuntimeError(
                    "The Lyrion server did not return a valid duration for playlist "
                    "track {}.".format(index + 1)
                ) from exc
            if not math.isfinite(duration) or duration < 0:
                raise RuntimeError(
                    "The Lyrion server returned an invalid duration for playlist "
                    "track {}.".format(index + 1)
                )
            total_duration += duration
        return total_duration

    def volume(self):
        result = self.request(["mixer", "volume", "?"])
        if not isinstance(result, dict):
            raise RuntimeError("The Lyrion server returned an invalid volume response.")
        value = next(
            (
                result[key]
                for key in ("_p2", "_volume", "volume", "mixer_volume", "mixer volume")
                if key in result
            ),
            None,
        )
        try:
            volume = int(float(value))
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(
                "The Lyrion server did not return a numeric volume percentage."
            ) from exc
        if not 0 <= volume <= 100:
            raise RuntimeError("The Lyrion server returned a volume outside 0-100%.")
        return volume

    def command(self, *parts):
        self.request(list(parts))

    def artwork_url(self, track):
        artwork = track.get("artwork_url")
        if isinstance(artwork, str) and artwork:
            if artwork.startswith(("http://", "https://")):
                return artwork
            return urllib.parse.urljoin(self.base_url, artwork)
        cover_id = track.get("coverid") or track.get("id")
        if cover_id is None:
            return ""
        return "{}/music/{}/cover.jpg".format(
            self.base_url, urllib.parse.quote(str(cover_id), safe="")
        )


def main():
    query = urllib.parse.parse_qs(sys.argv[2].lstrip("?")) if len(sys.argv) > 2 else {}
    action = query.get("action", [""])[0]
    if action:
        try:
            if action not in PLAYER_COMMANDS:
                raise ValueError("Unknown Lyrion action: {}.".format(action))
            LyrionClient().command(*PLAYER_COMMANDS[action])
        except (RuntimeError, ValueError) as exc:
            xbmcgui.Dialog().notification(
                "Lyrion", str(exc), xbmcgui.NOTIFICATION_ERROR
            )
        return

    xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
    nowplaying.run_player(LyrionClient, LOGO_PATH, "Lyrion")


if __name__ == "__main__":
    main()
