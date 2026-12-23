An interactive Discord bot for Winter Solstice music announcements and other features

Options:

-h, --help					show this help message and exit
--token TOKEN				Discord bot token
--dj-name DJ_NAME			DJ/Host name for announcements (default: 'DJ')
--channel-id CHANNEL_ID		Channel ID for auto-announcements (optional)
--no-auto-announce			Disable automatic track announcements (commands only)
--interval INTERVAL			Polling interval in seconds for auto-announce (default: 5)
--wheel-chance CHANCE		Chance (0-1) of an automatic Wheel of Morality spin at each set change (default: 0.1, 0 disables)
--wheel-chant TEXT			Text shown while the Wheel of Morality spins (default: built-in line)

The bot monitors what Apple's Music.app is playing and pulls track artist, track album, track duration, and player position. It uses that information to make announcements in defined Discord channels when tracks change.

There are a number of commands that authorized Discord users can use. Options:

 ==General commands== 
  !help       		Shows this message
  !solstice   		Solstice greeting

==Countdown to the start of the stream==
  !countdown		Show the time left until the stream starts, plus the start in each reader's local time
  !setcountdown <YYYY-MM-DD> <HH:MM[:SS]> <time zone>
              		Set the start (Salonniere only). 24-hour time, seconds optional. Example:
              		!setcountdown 2027-12-21 18:00:30 America/New_York
              		The start can be in the past; !countdown then says the stream has started.

  Time zones are tz database names such as America/New_York, Europe/London, or UTC. Daylight
  saving is handled for you. The start is saved in countdown.json, so it survives restarts.
  Requires Python 3.9 or newer.

==Commands for finding out about the current track==
  !host       		Get the current host name
  !nowplaying, !np 	Get information about the currently playing track

==A voting board for showing appreciation for certain tracks===
  !board      		Show the most liked tracks (default: top 10)
  !like       		Vote for the currently playing track
  !total+     		Show how many likes the current track has
  
==Audio levels: flag sets that are too quiet so they can be fixed later==
  !levels, !quiet	Flag the current track as quiet. Logged to track_levels.csv
              		with time, track, artist, album, playback position, and who flagged it.
              		Each user can re-flag the same track after 5 minutes.

==Wheel of Morality==
  !wheel, !spin, !morality	Spin the wheel and get a numbered moral, e.g. "(#3) ..."
              		One spin per channel per 60 seconds (Salonnieres exempt).
  !addmoral <text>	Add a moral. Goes live immediately. One add per user per 30 seconds.
  !rmmoral <number>	Remove a moral by number (Salonniere only). The bot shows the moral
              		and waits for a ✅ reaction before removing it.

  Morals live in morals.txt, one per line. The number is the line number.
  Removed morals are commented out ("# removed by ...") rather than deleted, so numbers
  never shift. If you edit the file by hand, add new morals at the end and comment lines
  out instead of deleting them. Hand edits are picked up without a restart.
  Adds and removals are logged to moral_log.csv.

  When auto-announce is on, the wheel may spin by itself just before a new set is
  announced (see --wheel-chance). It never auto-spins for the track playing when the bot
  starts, or if anyone spun in the previous 15 minutes.

==Scoreboard options: keep track of whether things go smoothly or whether the forces of chaos leave their mark==
  !score      		Show the current scoreboard
  !cthulhu    		Award a point to Cthulhu for a mess-up
  !hometeam   		Award a point to the Home Team for smooth sailing
  !resetscore 		Reset the scoreboard

