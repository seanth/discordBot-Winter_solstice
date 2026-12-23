#!/usr/bin/env python3
"""
Winter Solstice Host & Track Announcer - Interactive Bot Version
Monitors Music.app and allows users to request track info via Discord commands
"""

import subprocess
import asyncio
import json
import sys
from datetime import datetime, timezone
from typing import Optional, Dict
import argparse
import csv
import random
import re
import traceback
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones


try:
    import discord
    from discord.ext import commands, tasks
except ImportError:
    print("Error: 'discord.py' library not found.")
    print("Please install it with: pip install discord.py --break-system-packages")
    sys.exit(1)

def text_or_unknown(text: str) -> str:
    """Stand-in for blank track metadata; Discord embed fields need a non-empty value"""
    return text if text.strip() else "Unknown"


class TrackVoting:
    def __init__(self, csv_file='track_votes.csv'):
        self.csv_file = csv_file
        self.current_track_votes = {}  # {user_id: True}
        self.current_track_info = None
        self.track_scores = {}  # Load existing scores from CSV
        
        # Load existing scores or create new CSV
        if Path(csv_file).exists():
            with open(csv_file, 'r', newline='', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    key = (row['track_name'], row['album'])
                    self.track_scores[key] = int(row['score'])
        else:
            with open(csv_file, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['track_name', 'album', 'score'])
    
    def can_vote(self, user_id: int) -> bool:
        """Check if user can vote for current track"""
        return user_id not in self.current_track_votes
    
    def add_vote(self, user_id: int, track_info: dict):
        """Record a vote"""
        # If track changed, reset votes for new track
        track_key = (track_info['name'], track_info['album'])
        if self.current_track_info != track_key:
            self.current_track_votes = {}
            self.current_track_info = track_key
        
        # Add vote
        self.current_track_votes[user_id] = True
        
        # Update score in memory
        if track_key not in self.track_scores:
            self.track_scores[track_key] = 0
        self.track_scores[track_key] += 1
        
        # Rewrite entire CSV with updated scores
        self._save_scores()
    
    # def _save_scores(self):
    #     """Save all scores to CSV"""
    #     with open(self.csv_file, 'w', newline='', encoding='utf-8') as f:
    #         writer = csv.writer(f)
    #         writer.writerow(['track_name', 'album', 'score'])
            
    #         # Sort by score descending for easy viewing
    #         def get_score(item):
    #             """Extract score from track_scores item for sorting"""
    #             key, score = item
    #             return score

    #         # Sort by score descending for easy viewing
    #         for (track_name, album), score in sorted(
    #             self.track_scores.items(), 
    #             key=lambda x: x[1], 
    #             reverse=True
    #         ):
    #             writer.writerow([track_name, album, score])

    def _save_scores(self):
        """Save all scores to CSV"""
        with open(self.csv_file, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['track_name', 'album', 'score'])
            
            # Convert to list of tuples for sorting
            track_list = []
            for (track_name, album), score in self.track_scores.items():
                track_list.append((track_name, album, score))
            
            # Sort by score (highest first) - third element is the score
            def get_vote_count(track_tuple):
                return track_tuple[2]
            
            track_list.sort(reverse=True, key=get_vote_count)
            
            # Write sorted tracks
            for track_name, album, score in track_list:
                writer.writerow([track_name, album, score])
    
    def get_current_votes(self, track_info: dict) -> int:
        """Get this session's vote count for a track (0 if the stored votes are for another track)"""
        if self.current_track_info != (track_info['name'], track_info['album']):
            return 0
        return len(self.current_track_votes)
    
    def get_track_total_score(self, track_info: dict) -> int:
        """Get total score for a track across all time"""
        track_key = (track_info['name'], track_info['album'])
        return self.track_scores.get(track_key, 0)

class LevelFlags:
    """
    Records reports that a track/set is too quiet.

    Every flag is appended to a CSV as its own row, including the playback
    position at the time of the flag. Sets run ~2 hours, so knowing *where*
    in the set people noticed the drop is more useful than a bare count.
    """

    # A user may flag the same track again after this many seconds,
    # so separate quiet stretches within one long set can each be logged.
    COOLDOWN_SECONDS = 300

    FIELDS = ['timestamp', 'track_name', 'artist', 'album', 'position', 'flagged_by']

    def __init__(self, csv_file='track_levels.csv'):
        self.csv_file = csv_file
        self.flag_counts = {}   # {(track_name, artist, album): count}
        self.last_flag = {}     # {(user_id, track_key): datetime}

        if Path(csv_file).exists():
            with open(csv_file, 'r', newline='', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    key = (row['track_name'], row['artist'], row['album'])
                    self.flag_counts[key] = self.flag_counts.get(key, 0) + 1
        else:
            with open(csv_file, 'w', newline='', encoding='utf-8') as f:
                csv.writer(f).writerow(self.FIELDS)

    @staticmethod
    def track_key(track_info: dict) -> tuple:
        return (track_info['name'], track_info['artist'], track_info['album'])

    def seconds_until_can_flag(self, user_id: int, track_info: dict) -> int:
        """Return 0 if the user can flag now, else seconds remaining on cooldown"""
        last = self.last_flag.get((user_id, self.track_key(track_info)))
        if last is None:
            return 0
        elapsed = (datetime.now() - last).total_seconds()
        return max(0, int(self.COOLDOWN_SECONDS - elapsed))

    def add_flag(self, user_id: int, user_name: str, track_info: dict) -> int:
        """Append a flag to the CSV and return the track's all-time flag count"""
        key = self.track_key(track_info)
        now = datetime.now()

        position = track_info.get('position')
        position_str = SolsticeMusicBot.format_duration(position) if position is not None else ''

        with open(self.csv_file, 'a', newline='', encoding='utf-8') as f:
            csv.writer(f).writerow([
                now.isoformat(timespec='seconds'),
                track_info['name'],
                track_info['artist'],
                track_info['album'],
                position_str,
                user_name,
            ])

        self.last_flag[(user_id, key)] = now
        self.flag_counts[key] = self.flag_counts.get(key, 0) + 1
        return self.flag_counts[key]

    def get_flag_count(self, track_info: dict) -> int:
        return self.flag_counts.get(self.track_key(track_info), 0)


class MoralWheel:
    """
    Wheel of Morality: a plain-text list of morals, one per line.

    A moral's number is its line number in morals.txt. Blank lines and lines
    starting with '#' are skipped but still counted, so numbers never shift.
    Removing a moral comments its line out instead of deleting it, which keeps
    the numbering stable and leaves a record in the file.

    Adds and removals are also logged to moral_log.csv.
    """

    MAX_LENGTH = 300
    LOG_FIELDS = ['timestamp', 'action', 'number', 'text', 'user']

    def __init__(self, morals_file='morals.txt', log_file='moral_log.csv'):
        self.morals_file = Path(morals_file)
        self.log_file = Path(log_file)
        self.lines = []          # raw lines; index 0 is moral #1
        self._mtime = None
        self.drawn = set()       # numbers already drawn this round
        self.last_drawn = None
        self.last_spin_time = None

        if not self.morals_file.exists():
            self.morals_file.write_text('', encoding='utf-8')
        if not self.log_file.exists():
            with open(self.log_file, 'w', newline='', encoding='utf-8') as f:
                csv.writer(f).writerow(self.LOG_FIELDS)

        self._refresh(force=True)

    # ---------- file handling ----------

    def _refresh(self, force=False):
        """Reload morals.txt if it changed on disk (e.g. hand-edited)"""
        mtime = self.morals_file.stat().st_mtime_ns
        if force or mtime != self._mtime:
            self.lines = self.morals_file.read_text(encoding='utf-8-sig').splitlines()
            self._mtime = mtime

    def _write_all(self):
        """Rewrite morals.txt safely (write temp file, then swap it in)"""
        tmp = self.morals_file.with_suffix('.tmp')
        tmp.write_text('\n'.join(self.lines) + '\n', encoding='utf-8')
        tmp.replace(self.morals_file)
        self._refresh(force=True)

    def _log(self, action: str, number: int, text: str, user: str):
        with open(self.log_file, 'a', newline='', encoding='utf-8') as f:
            csv.writer(f).writerow([
                datetime.now().isoformat(timespec='seconds'), action, number, text, user
            ])

    # ---------- lookups ----------

    @staticmethod
    def _is_active(line: str) -> bool:
        stripped = line.strip()
        return bool(stripped) and not stripped.startswith('#')

    def active_numbers(self) -> list:
        self._refresh()
        return [i + 1 for i, line in enumerate(self.lines) if self._is_active(line)]

    def status(self, number: int) -> str:
        """'active', 'removed', 'blank', or 'missing'"""
        self._refresh()
        if number < 1 or number > len(self.lines):
            return 'missing'
        line = self.lines[number - 1].strip()
        if not line:
            return 'blank'
        if line.startswith('#'):
            return 'removed'
        return 'active'

    def get(self, number: int) -> Optional[str]:
        if self.status(number) != 'active':
            return None
        return self.lines[number - 1].strip()

    # ---------- actions ----------

    def draw(self) -> Optional[tuple]:
        """
        Pick a moral. Every live moral comes up once before any repeats;
        new morals join the current round. Returns (number, text) or None.
        """
        active = set(self.active_numbers())
        if not active:
            return None

        remaining = active - self.drawn
        if not remaining:
            # New round. Avoid repeating the moral that was just shown.
            self.drawn.clear()
            remaining = set(active)
            if len(remaining) > 1:
                remaining.discard(self.last_drawn)

        number = random.choice(sorted(remaining))
        self.drawn.add(number)
        self.last_drawn = number
        self.last_spin_time = datetime.now()
        return number, self.lines[number - 1].strip()

    def spun_within(self, seconds: int) -> bool:
        if self.last_spin_time is None:
            return False
        return (datetime.now() - self.last_spin_time).total_seconds() < seconds

    def add(self, text: str, user: str) -> int:
        """Add a moral and return its number. Raises ValueError with a user-facing reason."""
        text = ' '.join(text.split())   # collapse newlines/extra spaces into one line
        if not text:
            raise ValueError("A moral needs some text.")
        if text.startswith('#'):
            raise ValueError("Morals can't start with `#` (that marks removed lines).")
        if len(text) > self.MAX_LENGTH:
            raise ValueError(f"That's {len(text)} characters. Keep morals under {self.MAX_LENGTH}.")

        active = self.active_numbers()   # also refreshes from disk
        for n in active:
            if self.lines[n - 1].strip().casefold() == text.casefold():
                raise ValueError(f"That moral is already on the wheel as #{n}.")

        self.lines.append(text)
        self._write_all()
        number = len(self.lines)
        self._log('add', number, text, user)
        return number

    def remove(self, number: int, user: str, expected_text: Optional[str] = None) -> str:
        """
        Comment out a moral. If expected_text is given, refuse when the line
        no longer matches (the file changed between the echo and the confirm).
        Returns the removed text. Raises ValueError with a user-facing reason.
        """
        text = self.get(number)
        if text is None:
            raise ValueError(self.describe_unavailable(number))
        if expected_text is not None and text != expected_text:
            raise ValueError(f"Moral #{number} changed before you confirmed. Nothing was removed.")

        date = datetime.now().strftime('%Y-%m-%d')
        self.lines[number - 1] = f"# removed by {user} {date}: {text}"
        self._write_all()
        self.drawn.discard(number)
        self._log('remove', number, text, user)
        return text

    def describe_unavailable(self, number: int) -> str:
        state = self.status(number)
        if state == 'removed':
            return f"Moral #{number} has already been removed."
        if state == 'blank':
            return f"Line #{number} is blank, so there's no moral to remove."
        return f"There is no moral #{number}."


class StreamCountdown:
    """
    Start time of the Solstice audio stream, stored in countdown.json, e.g.
    {"start": "2027-12-21 18:00", "timezone": "America/New_York"}

    The file is read on every use, so hand edits are picked up without a restart.
    """

    def __init__(self, json_file='countdown.json'):
        self.json_file = Path(json_file)

    @staticmethod
    def parse(start: str, zone: str) -> tuple:
        """
        Convert a local start time and time zone name to (UTC datetime, zone name).
        Raises ValueError with a user-facing reason.
        """
        # Seconds are optional
        time_format = '%H:%M:%S' if start.count(':') == 2 else '%H:%M'
        try:
            local = datetime.strptime(start, f'%Y-%m-%d {time_format}')
        except ValueError:
            raise ValueError("I couldn't read that date and time. Use `YYYY-MM-DD HH:MM` or "
                             "`YYYY-MM-DD HH:MM:SS` in 24-hour time, e.g. `2027-12-21 18:00:30`.") from None

        zones = {name.casefold(): name for name in available_timezones()}
        zone_name = zones.get(zone.strip().casefold())
        if zone_name is None:
            raise ValueError("I don't know that time zone. Use a name like `America/New_York`, "
                             "`America/Los_Angeles`, `Europe/London`, or `UTC`. Full list: "
                             "<https://en.wikipedia.org/wiki/List_of_tz_database_time_zones>")

        tz = ZoneInfo(zone_name)
        try:
            start_utc = local.replace(tzinfo=tz).astimezone(timezone.utc)
            exists = start_utc.astimezone(tz).replace(tzinfo=None) == local
        except OverflowError:
            raise ValueError("That year is out of range.") from None
        if not exists:
            raise ValueError("That time is skipped by a daylight saving change in that time zone.")
        return start_utc, zone_name

    def set(self, start: str, zone: str) -> datetime:
        """
        Save a new start time and return it in UTC. Past times are allowed.
        Raises ValueError with a user-facing reason.
        """
        start_utc, zone_name = self.parse(start, zone)
        self.json_file.write_text(
            json.dumps({'start': start, 'timezone': zone_name}, indent=2) + '\n', encoding='utf-8')
        return start_utc

    def get(self) -> Optional[datetime]:
        """Return the start time in UTC, or None if it isn't set. Raises ValueError if the file is bad."""
        if not self.json_file.exists():
            return None
        try:
            data = json.loads(self.json_file.read_text(encoding='utf-8-sig'))
            start, zone = str(data['start']), str(data['timezone'])
        except (ValueError, KeyError, TypeError):
            raise ValueError(f"{self.json_file} is damaged. Set the start again with `!setcountdown`.") from None
        return self.parse(start, zone)[0]

    @staticmethod
    def format_remaining(seconds: int) -> str:
        """Format seconds as e.g. '2 days, 3 hours, 1 minute, 5 seconds', leaving out zeros"""
        parts = []
        for unit, size in (('day', 86400), ('hour', 3600), ('minute', 60), ('second', 1)):
            count, seconds = divmod(seconds, size)
            if count:
                parts.append(f"{count} {unit}{'' if count == 1 else 's'}")
        return ', '.join(parts)


class Scoreboard:
    def __init__(self):
        self.cthulhu = 0
        self.home_team = 0
    
    def add_cthulhu(self):
        self.cthulhu += 1
    
    def add_home_team(self):
        self.home_team += 1
    
    def get_scores(self):
        return self.cthulhu, self.home_team

class MusicAppMonitor:
    """Monitors Music.app on macOS using AppleScript"""
    
    def __init__(self):
        self.last_track_info = None
        self.current_track_info = None
        self.track_start_time = None
    
    def get_current_track(self) -> Optional[Dict[str, str]]:
        """
        Get currently playing track from Music.app
        Returns dict with track info or None if nothing is playing
        """
        applescript = '''
        tell application "Music"
            if player state is playing then
                set trackName to name of current track
                set trackArtist to artist of current track
                set trackAlbum to album of current track
                set trackDuration to duration of current track
                set playerPosition to player position
                return trackName & "|" & trackArtist & "|" & trackAlbum & "|" & trackDuration & "|" & playerPosition
            else
                return "NOT_PLAYING"
            end if
        end tell
        '''
        
        try:
            result = subprocess.run(
                ['osascript', '-e', applescript],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            if result.returncode != 0:
                return None
            
            output = result.stdout.strip()
            
            if output == "NOT_PLAYING":
                return None
            
            # Parse the result
            parts = output.split('|')
            if len(parts) >= 5:
                track_info = {
                    'name': parts[0],
                    'artist': parts[1],
                    'album': parts[2],
                    'duration': float(parts[3]),
                    'position': float(parts[4])
                }
                
                # Update current track and track start time
                if self.current_track_info is None or \
                   self.current_track_info['name'] != track_info['name']:
                    self.track_start_time = datetime.now()
                
                self.current_track_info = track_info
                return track_info
            
            return None
            
        except Exception as e:
            print(f"Error getting current track: {e}")
            return None
    
    def has_track_changed(self, current_track: Optional[Dict]) -> bool:
        """Check if the track has changed since last announcement"""
        # Compare only track identity (name, artist, album), not position/duration
        if current_track is None and self.last_track_info is None:
            return False
        
        if current_track is None or self.last_track_info is None:
            self.last_track_info = current_track
            return True
        
        # Compare track identity fields only
        current_identity = (
            current_track.get('name'),
            current_track.get('artist'),
            current_track.get('album')
        )
        last_identity = (
            self.last_track_info.get('name'),
            self.last_track_info.get('artist'),
            self.last_track_info.get('album')
        )
        
        if current_identity != last_identity:
            self.last_track_info = current_track
            return True
        
        return False
    
    def get_track_elapsed_time(self) -> str:
        """Get how long the current track has been playing"""
        if self.track_start_time:
            elapsed = datetime.now() - self.track_start_time
            minutes = int(elapsed.total_seconds() // 60)
            seconds = int(elapsed.total_seconds() % 60)
            return f"{minutes}:{seconds:02d}"
        return "Unknown"


class SolsticeMusicBot(commands.Bot):
    """Discord bot for Winter Solstice music announcements"""
    
    def __init__(self, dj_name: str, announcement_channel_id: Optional[int], 
                 auto_announce: bool, poll_interval: int,
                 wheel_chance: float = 0.3, wheel_chant: str = None):
        intents = discord.Intents.default()
        intents.message_content = True

        super().__init__(command_prefix='!', intents=intents)

        self.dj_name = dj_name
        self.announcement_channel_id = announcement_channel_id
        self.auto_announce = auto_announce
        self.poll_interval = poll_interval
        self.monitor = MusicAppMonitor()
        self.announcement_channel = None
        # Wheel of Morality
        self.wheel_chance = wheel_chance
        self.wheel_chant = wheel_chant or DEFAULT_WHEEL_CHANT
        self.seen_first_track = False   # no auto-spin for the track playing at startup

    async def setup_hook(self):
        """Called when bot is starting up"""
        if self.auto_announce:
            self.track_monitor.start()
    
    async def on_ready(self):
        """Called when bot is ready"""
        print("=" * 60)
        print(f"Bot logged in as {self.user}")
        print(f"Bot Name: {self.dj_name}")
        print(f"Auto-announce: {self.auto_announce}")
        if self.auto_announce:
            print(f"Poll interval: {self.poll_interval} seconds")
            print(f"Wheel auto-spin chance per set change: {self.wheel_chance:.0%}")
        print(f"Morals on the wheel: {len(wheel.active_numbers())}")
        print("=" * 60)
        print("\nAvailable commands:")
        print("  !nowplaying (or !np) - Get current track info")
        print("  !host - Get current host name")
        print("  !solstice - Show welcome message")
        print("  !countdown - Show the time left until the stream starts")
        print("  !setcountdown <YYYY-MM-DD> <HH:MM[:SS]> <time zone> - Set the stream start (admin only)")
        print("  !score - Show the scoreboard")
        print("  !cthulhu - Give Cthulhu a point (admin only)")
        print("  !hometeam - Give the hometeam a point (admin only)")
        print("  !resetscore - Reset the scoreboard (admin only)")
        print("  !like (or !+) - Like the currently playing track")
        print("  !total+ (or !t+, !tl) - See likes for currently playing track")
        print("  !board - See top 10 most liked tracks")
        print("  !board 5 - See top 5 most liked tracks")
        print("  !levels (or !quiet) - Flag the current track as too quiet")
        print("  !wheel (or !spin, !morality) - Spin the Wheel of Morality")
        print("  !addmoral <text> - Add a moral to the wheel")
        print("  !rmmoral <number> - Remove a moral (admin only)")
        print("  !help - Show all commands")
        print("\nPress Ctrl+C to stop")
        print("=" * 60)
        
        # Get announcement channel if specified
        if self.announcement_channel_id:
            self.announcement_channel = self.get_channel(self.announcement_channel_id)
            # if self.announcement_channel:
            #     await self.send_session_start()
    
    @tasks.loop(seconds=5)
    async def track_monitor(self):
        """Background task that monitors for track changes"""
        try:
            current_track = self.monitor.get_current_track()
            
            if current_track and self.monitor.has_track_changed(current_track):
                if self.seen_first_track:
                    # A real set change, not just the bot starting up mid-set
                    await self.maybe_auto_spin()
                self.seen_first_track = True
                await self.announce_track(current_track)
        except Exception as e:
            print(f"Error in track monitor: {e}")

    async def maybe_auto_spin(self):
        """Occasionally spin the Wheel of Morality between sets"""
        if not self.announcement_channel or self.wheel_chance <= 0:
            return
        if wheel.spun_within(WHEEL_AUTO_QUIET_SECONDS):
            return   # someone spun recently; don't pile on
        if random.random() >= self.wheel_chance:
            return
        print("🎡 Wheel of Morality, turn-turn-turn, tell us the lesson that we should learn...")
        await spin_wheel(self.announcement_channel)

    async def on_command_error(self, ctx, error):
        """Reply to common command errors instead of failing silently"""
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingRole):
            await ctx.send(f"Only {error.missing_role}s can use `!{ctx.command.name}`.")
            return
        if isinstance(error, commands.NoPrivateMessage):
            await ctx.send("That command only works in the server, not in DMs.")
            return
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"Slow down. Try `!{ctx.command.name}` again in {int(error.retry_after) + 1}s.")
            return
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            usage = f"!{ctx.command.name} {ctx.command.signature}".strip()
            await ctx.send(f"Usage: `{usage}`")
            return
        # Anything else: print the full traceback like discord.py does by default
        print(f"Error in command !{ctx.command}:", file=sys.stderr)
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
    
    @track_monitor.before_loop
    async def before_track_monitor(self):
        """Wait until bot is ready before starting monitor"""
        await self.wait_until_ready()
    
    async def announce_track(self, track_info: Dict[str, str]):
        """Announce a track change to the announcement channel"""
        if not self.announcement_channel:
            return
        
        embed = discord.Embed(
            title="🎵 Now Playing",
            description=f"**{track_info['name']}**",
            color=0x35c9ff,
            #timestamp=datetime.utcnow()
        )
        
        embed.add_field(name="Artist", value=text_or_unknown(track_info['artist']), inline=True)
        embed.add_field(name="Album", value=text_or_unknown(track_info['album']), inline=True)
        
        # Add duration if available
        if 'duration' in track_info:
            duration_str = self.format_duration(track_info['duration'])
            embed.add_field(name="Duration", value=duration_str, inline=True)
        
        # embed.set_footer(text=f"{self.dj_name}")
        
        try:
            await self.announcement_channel.send(embed=embed)
            print(f"✓ Announced: {track_info['name']} - {track_info['artist']}")
        except Exception as e:
            print(f"✗ Error announcing track: {e}")
    
    # async def send_session_start(self):
    #     """Send session start message"""
    #     if not self.announcement_channel:
    #         return
        
    #     embed = discord.Embed(
    #         title="Winter Solstice Stream Started",
    #         description=f"{self.dj_name} is now live!",
    #         color=0x35c9ff,
    #         timestamp=datetime.utcnow()
    #     )
        
    #     embed.add_field(
    #         name="Commands",
    #         value="Use `!nowplaying` or `!np` to see what's currently playing",
    #         inline=False
    #     )
        
    #     try:
    #         await self.announcement_channel.send(embed=embed)
    #     except Exception as e:
    #         print(f"✗ Error sending session start: {e}")
    
    @staticmethod
    def format_duration(seconds: float) -> str:
        """Format duration in seconds to MM:SS"""
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{minutes}:{secs:02d}"


### Create bot instance (will be initialized in main())
bot = None

### Initialize scoreboard
scoreboard = Scoreboard()

### Initialize voting system
voting = TrackVoting()

### Initialize level (quiet track) flags
levels = LevelFlags()

### Wheel of Morality
wheel = MoralWheel()

### Countdown to the start of the stream
countdown = StreamCountdown()

ADMIN_ROLE = 'Salonniere'
DEFAULT_WHEEL_CHANT = "🎡 Wheel of Morality, turn-turn-turn, tell us the lesson that we should learn..."
WHEEL_CHANNEL_COOLDOWN_SECONDS = 60    # manual spins per channel (admins exempt)
WHEEL_AUTO_QUIET_SECONDS = 15 * 60     # skip an auto-spin if anyone spun this recently
RMMORAL_CONFIRM_SECONDS = 30
NO_MENTIONS = discord.AllowedMentions.none()   # morals can never ping anyone

_last_channel_spin = {}   # {channel_id: datetime}


def is_admin(member) -> bool:
    return any(getattr(role, 'name', None) == ADMIN_ROLE for role in getattr(member, 'roles', []))


async def spin_wheel(channel):
    """Post the chant, build a little suspense, then reveal a moral"""
    drawn = wheel.draw()
    if drawn is None:
        await channel.send(
            "🎡 The Wheel of Morality is empty. Add the first lesson with `!addmoral <text>`.",
            allowed_mentions=NO_MENTIONS
        )
        return
    number, text = drawn

    chant = bot.wheel_chant
    message = await channel.send(chant, allowed_mentions=NO_MENTIONS)
    await asyncio.sleep(2)
    await message.edit(content=f"{chant}\n\n🎡 *click... click... click...*", allowed_mentions=NO_MENTIONS)
    await asyncio.sleep(2)
    await message.edit(content=f"{chant}\n\n**(#{number})** {text}", allowed_mentions=NO_MENTIONS)
    print(f"🎡 Wheel landed on #{number}: {text}")


@commands.command(name='wheel', aliases=['spin', 'morality'])
async def wheel_command(ctx):
    """Spin the Wheel of Morality"""
    channel_id = ctx.channel.id
    last = _last_channel_spin.get(channel_id)
    if last and not is_admin(ctx.author):
        wait = WHEEL_CHANNEL_COOLDOWN_SECONDS - (datetime.now() - last).total_seconds()
        if wait > 0:
            await ctx.send(f"The wheel is still settling. Try again in {int(wait) + 1}s.")
            return
    _last_channel_spin[channel_id] = datetime.now()
    await spin_wheel(ctx.channel)


@commands.command(name='addmoral')
@commands.cooldown(1, 30, commands.BucketType.user)
async def add_moral(ctx, *, text: str):
    """Add a moral to the Wheel of Morality"""
    try:
        number = wheel.add(text, str(ctx.author))
    except ValueError as reason:
        ctx.command.reset_cooldown(ctx)   # a rejected moral shouldn't cost a cooldown
        await ctx.send(str(reason), allowed_mentions=NO_MENTIONS)
        return
    await ctx.send(f"🎡 Added to the wheel as **#{number}**.")
    print(f"🎡 Moral #{number} added by {ctx.author}")


@commands.command(name='rmmoral')
@commands.guild_only()
@commands.has_role(ADMIN_ROLE)
async def remove_moral(ctx, number: str):
    """Remove a moral from the wheel by its number (admin only)"""
    match = re.fullmatch(r'#?(\d+)', number.strip())
    if not match:
        await ctx.send("Usage: `!rmmoral <number>`, e.g. `!rmmoral 3` or `!rmmoral #3`")
        return
    n = int(match.group(1))

    text = wheel.get(n)
    if text is None:
        await ctx.send(wheel.describe_unavailable(n))
        return

    prompt = await ctx.send(
        f"Remove this moral? React with ✅ within {RMMORAL_CONFIRM_SECONDS}s to confirm.\n"
        f"**(#{n})** {text}",
        allowed_mentions=NO_MENTIONS
    )
    await prompt.add_reaction('✅')

    def confirmed(reaction, user):
        return (user.id == ctx.author.id
                and reaction.message.id == prompt.id
                and str(reaction.emoji) == '✅')

    try:
        await bot.wait_for('reaction_add', timeout=RMMORAL_CONFIRM_SECONDS, check=confirmed)
    except asyncio.TimeoutError:
        await ctx.send(f"No confirmation. Moral #{n} was not removed.")
        return

    try:
        wheel.remove(n, str(ctx.author), expected_text=text)
    except ValueError as reason:
        await ctx.send(str(reason))
        return
    await ctx.send(f"Moral #{n} removed. The line stays in morals.txt, commented out.")
    print(f"🎡 Moral #{n} removed by {ctx.author}")

@commands.command(name='levels', aliases=['quiet'])
async def flag_levels(ctx):
    """Flag the currently playing track as too quiet"""
    track_info = bot.monitor.get_current_track()

    if not track_info:
        embed = discord.Embed(
            title="Nothing Playing",
            description="Can't flag levels when nothing is playing",
            color=0x808080
        )
        await ctx.send(embed=embed)
        return

    wait = levels.seconds_until_can_flag(ctx.author.id, track_info)
    if wait > 0:
        embed = discord.Embed(
            title="Already Flagged",
            description=(f"You flagged **{track_info['name']}** recently. "
                         f"You can flag it again in {bot.format_duration(wait)}."),
            color=0x808080
        )
        await ctx.send(embed=embed)
        return

    total = levels.add_flag(ctx.author.id, str(ctx.author), track_info)

    embed = discord.Embed(
        title="🔉 Levels Flagged",
        description=f"**{track_info['name']}** flagged as quiet",
        color=0xF1C40F
    )
    embed.add_field(name="At", value=bot.format_duration(track_info['position']), inline=True)
    embed.add_field(name="Times Flagged", value=str(total), inline=True)

    await ctx.send(embed=embed)
    print(f"🔉 Levels flagged by {ctx.author}: {track_info['name']} @ "
          f"{bot.format_duration(track_info['position'])} (total {total})")

@commands.command(name='like', aliases=['+'])
async def like_track(ctx):
    """Vote for the currently playing track"""
    track_info = bot.monitor.get_current_track()
    
    if not track_info:
        embed = discord.Embed(
            title="Nothing Playing",
            description="Can't vote when nothing is playing",
            color=0x808080
        )
        await ctx.send(embed=embed)
        return

    # Check if track changed and reset votes if needed
    current_track = (track_info['name'], track_info['album'])
    if voting.current_track_info != current_track:
        voting.current_track_votes = {}
        voting.current_track_info = current_track
    
    # Check if user already voted
    if not voting.can_vote(ctx.author.id):
        embed = discord.Embed(
            title="Already Voted",
            description=f"You've already liked **{track_info['name']}**",
            color=0x808080
        )
        await ctx.send(embed=embed)
        return
    
    # Add vote
    #voting.add_vote(ctx.author.id, ctx.author.name, track_info)
    voting.add_vote(ctx.author.id, track_info)
    vote_count = voting.get_current_votes(track_info)
    
    embed = discord.Embed(
        title="+++Set Liked+++",
        description=f"**{track_info['name']}** by {track_info['artist']}",
        color=0xFF1493
    )
    embed.add_field(name="Total Likes", value=str(vote_count), inline=True)
    
    await ctx.send(embed=embed)

@commands.command(name='total+', aliases=['t+', 'tl'])
async def show_current_likes(ctx):
    """Show how many likes the current track has"""
    track_info = bot.monitor.get_current_track()
    
    if not track_info:
        embed = discord.Embed(
            title="Nothing Playing",
            description="Nothing is currently playing",
            color=0x808080
        )
        await ctx.send(embed=embed)
        return
    
    current_votes = voting.get_current_votes(track_info)
    total_score = voting.get_track_total_score(track_info)
    
    embed = discord.Embed(
        title="+++Set Likes+++",
        description=f"**{track_info['name']}**\n{track_info['artist']}",
        color=0xFF1493
    )
    embed.add_field(name="This Session", value=str(current_votes), inline=True)
    embed.add_field(name="All Time", value=str(total_score), inline=True)
    
    await ctx.send(embed=embed)

@commands.command(name='board')
async def show_leaderboard(ctx, limit: int = 10):
    """Show the most liked tracks (default: top 10)"""
    if not voting.track_scores:
        embed = discord.Embed(
            title="Track Likes",
            description="No tracks have been liked yet",
            color=0x808080
        )
        await ctx.send(embed=embed)
        return
    
    # Get sorted tracks (already sorted in track_scores via _save_scores)
    sorted_tracks = sorted(
        voting.track_scores.items(),
        key=lambda x: x[1],
        reverse=True
    )
    
    # Limit to top N
    top_tracks = sorted_tracks[:limit]
    
    # Build the leaderboard
    leaderboard_text = ""
    for i, ((track_name, album), score) in enumerate(top_tracks, 1):
        leaderboard_text += f"{i}. **{track_name}**  —  _{text_or_unknown(album)}_ — {score} ❤️\n\n"
    
    embed = discord.Embed(
        title=f"Top {len(top_tracks)} Liked Sets",
        description=leaderboard_text or "No sets liked yet",
        color=0xFF1493
    )
    embed.set_footer(text=f"Total tracks with likes: {len(voting.track_scores)}")
    
    await ctx.send(embed=embed)

@commands.command(name='nowplaying', aliases=['np'])
async def now_playing(ctx):
    """Get information about the currently playing track"""
    track_info = bot.monitor.get_current_track()
    
    if not track_info:
        embed = discord.Embed(
            title="Nothing Playing",
            description="No track is currently playing or none can be detected",
            color=0x35c9ff
        )
        await ctx.send(embed=embed)
        return
    
    embed = discord.Embed(
        title="🎵 Currently Playing",
        description=f"**{track_info['name']}**",
        color=0x35c9ff,
        #timestamp=datetime.utcnow()
    )
    
    embed.add_field(name="Artist", value=text_or_unknown(track_info['artist']), inline=True)
    embed.add_field(name="Album", value=text_or_unknown(track_info['album']), inline=True)
    
    # Add duration info
    if 'duration' in track_info:
        duration_str = bot.format_duration(track_info['duration'])
        position_str = bot.format_duration(track_info['position'])
        embed.add_field(
            name="Progress", 
            value=f"{position_str} / {duration_str}", 
            inline=True
        )
    
    # Add elapsed time since track started
    # elapsed = bot.monitor.get_track_elapsed_time()
    # embed.add_field(name="Playing For", value=elapsed, inline=True)
    
    # embed.set_footer(text=f"{bot.dj_name}")
    
    await ctx.send(embed=embed)


@commands.command(name='host')
async def current_dj(ctx):
    """Get the current host name"""
    track_info = bot.monitor.get_current_track()
    # embed = discord.Embed(
    #     title="🎧 Current host",
    #     description=f"**{bot.dj_name}**",
    #     color=0x9B59B6
    # )
    if not track_info:
        embed = discord.Embed(
            title="🎧 Current Host",
            description="No track currently playing",
            color=0x35c9ff
        )
    else:
        embed = discord.Embed(
            title="🎧 Current Host",
            description=f"**{track_info['artist']}**",
            color=0x35c9ff
        )
    
    await ctx.send(embed=embed)


@commands.command(name='solstice', aliases=['ktfl'])
async def keep_fires_lit(ctx):
    """Solstice greeting"""
    embed = discord.Embed(
        title="Keeping the fires lit on the longest night.",
        description="'This is what it is to be human: to see the essential existential futility of all action, all striving -- and to act, to strive.'\n -Spider Robinson, 'Stardance'",
        color=0x35c9ff
    )
    await ctx.send(embed=embed)

###Countdown commands
@commands.command(name='countdown')
async def show_countdown(ctx):
    """Show the time left until the Solstice stream starts"""
    try:
        start = countdown.get()
    except ValueError as reason:
        await ctx.send(str(reason))
        return
    if start is None:
        await ctx.send("The stream start time hasn't been set yet.")
        return

    remaining = int((start - datetime.now(timezone.utc)).total_seconds())
    # Discord shows <t:...> timestamps in each reader's own time zone
    stamp = int(start.timestamp())
    if remaining > 0:
        embed = discord.Embed(
            title="⏳ Countdown to the Solstice Stream",
            description=f"**{countdown.format_remaining(remaining)}**",
            color=0x35c9ff
        )
        embed.add_field(name="Starts (your local time)", value=f"<t:{stamp}:F>", inline=False)
    else:
        embed = discord.Embed(
            title="🔥 The Solstice stream has started",
            description=f"Started <t:{stamp}:R>",
            color=0xFF6B35
        )
    await ctx.send(embed=embed)


@commands.command(name='setcountdown', usage='<YYYY-MM-DD> <HH:MM[:SS]> <time zone>')
@commands.guild_only()
@commands.has_role(ADMIN_ROLE)
async def set_countdown(ctx, date: str, time: str, *, zone: str):
    """Set the stream start, e.g. !setcountdown 2027-12-21 18:00 America/New_York (admin only)"""
    try:
        start = countdown.set(f"{date} {time}", zone)
    except ValueError as reason:
        await ctx.send(str(reason))
        return
    # Discord's timestamp leaves out seconds, so repeat the time as entered
    await ctx.send(f"⏳ Stream start set to {date} {time} {zone}: "
                   f"<t:{int(start.timestamp())}:F> in your local time.")
    print(f"⏳ Countdown set to {date} {time} {zone} by {ctx.author}")


###Scoreboard commands
# Admin-only commands using role check
@commands.command(name='cthulhu', aliases=['cthulu'])
@commands.has_role('Salonniere')  #(admin only)
async def add_cthulhu_point(ctx):
    """Award a point to Cthulhu for a mess-up"""
    scoreboard.add_cthulhu()
    cthulhu, home = scoreboard.get_scores()
    
    embed = discord.Embed(
        title="🐙",
        description="Why can't we have nice things?",
        color=0x1a0033
    )
    embed.add_field(name="Cthulhu", value=str(cthulhu), inline=True)
    embed.add_field(name="Home Team", value=str(home), inline=True)
    
    await ctx.send(embed=embed)

@commands.command(name='hometeam')
@commands.has_role('Salonniere')  #(admin only)
async def add_home_team_point(ctx):
    """Award a point to the Home Team for smooth sailing"""
    scoreboard.add_home_team()
    cthulhu, home = scoreboard.get_scores()
    
    embed = discord.Embed(
        title="🔥",
        description="Let's go.",
        color=0xFF6B35
    )
    embed.add_field(name="Cthulhu", value=str(cthulhu), inline=True)
    embed.add_field(name="Home Team", value=str(home), inline=True)
    
    await ctx.send(embed=embed)

# Public command - anyone can check the score
@commands.command(name='score')
async def show_score(ctx):
    """Show the current scoreboard"""
    cthulhu, home = scoreboard.get_scores()
    
    embed = discord.Embed(
        title="Winter Solstice Scoreboard",
        description="Cthulhu vs. The Home Team",
        color=0x9B59B6
    )
    embed.add_field(name="Cthulhu (🐙)", value=str(cthulhu), inline=True)
    embed.add_field(name="Home Team (🔥)", value=str(home), inline=True)
    
    # Add a fun winner indicator
    if cthulhu > home:
        embed.set_footer(text="The darkness spreads... 🐙")
    elif home > cthulhu:
        embed.set_footer(text="Keeping the fires lit... 🔥")
    else:
        embed.set_footer(text="Perfectly balanced... ⚖️")
    
    await ctx.send(embed=embed)

# Optional: Reset command (admin only)
@commands.command(name='resetscore')
@commands.has_role('Salonniere')
async def reset_score(ctx):
    """Reset the scoreboard"""
    scoreboard.cthulhu = 0
    scoreboard.home_team = 0
    
    embed = discord.Embed(
        title="Scoreboard Reset",
        description="The slate is clean",
        color=0x808080
    )
    await ctx.send(embed=embed)



def main():
    global bot
    
    parser = argparse.ArgumentParser(
        description='Interactive Discord bot for Winter Solstice music announcements'
    )
    parser.add_argument(
        '--token',
        required=True,
        help='Discord bot token'
    )
    parser.add_argument(
        '--dj-name',
        default='DJ',
        help='DJ/Host name for announcements (default: DJ)'
    )
    parser.add_argument(
        '--channel-id',
        type=int,
        help='Channel ID for auto-announcements (optional)'
    )
    parser.add_argument(
        '--no-auto-announce',
        action='store_true',
        help='Disable automatic track announcements (commands only)'
    )
    parser.add_argument(
        '--interval',
        type=int,
        default=5,
        help='Polling interval in seconds for auto-announce (default: 5)'
    )
    
    parser.add_argument(
        '--wheel-chance',
        type=float,
        default=0.1,
        help='Chance (0-1) of an automatic Wheel of Morality spin at each set change; 0 disables (default: 0.1)'
    )
    parser.add_argument(
        '--wheel-chant',
        default=None,
        help='Text shown while the Wheel of Morality spins (default: built-in line)'
    )

    args = parser.parse_args()
    if not 0 <= args.wheel_chance <= 1:
        parser.error('--wheel-chance must be between 0 and 1')

    # Create bot instance
    auto_announce = not args.no_auto_announce and args.channel_id is not None
    bot = SolsticeMusicBot(
        dj_name=args.dj_name,
        announcement_channel_id=args.channel_id,
        auto_announce=auto_announce,
        poll_interval=args.interval,
        wheel_chance=args.wheel_chance,
        wheel_chant=args.wheel_chant
    )
    
    # Add commands to bot
    bot.add_command(now_playing)
    bot.add_command(current_dj)
    bot.add_command(keep_fires_lit)
    # countdown commands
    bot.add_command(show_countdown)
    bot.add_command(set_countdown)
    # scoreboard commands
    bot.add_command(add_cthulhu_point)
    bot.add_command(add_home_team_point)
    bot.add_command(show_score)
    bot.add_command(reset_score)
    # voting commands
    bot.add_command(like_track)
    bot.add_command(show_current_likes)
    bot.add_command(show_leaderboard)
    # levels commands
    bot.add_command(flag_levels)
    # Wheel of Morality commands
    bot.add_command(wheel_command)
    bot.add_command(add_moral)
    bot.add_command(remove_moral)

    # Update track monitor interval if specified
    if auto_announce:
        bot.track_monitor.change_interval(seconds=args.interval)
    
    # Run the bot
    try:
        bot.run(args.token)
    except KeyboardInterrupt:
        print("\n\nStopping bot. Daisy, Daisy / Give me your answer, do....")
        sys.exit(0)
    except discord.errors.LoginFailure:
        print("\n✗ Error: Invalid bot token")
        sys.exit(1)


if __name__ == "__main__":
    main()