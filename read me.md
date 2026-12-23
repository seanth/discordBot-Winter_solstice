An interactive Discord bot for Winter Solstice music announcements and other features

Options:

-h, --help					show this help message and exit
--token TOKEN				Discord bot token
--dj-name DJ_NAME			DJ/Host name for announcements (default: 'DJ')
--channel-id CHANNEL_ID		Channel ID for auto-announcements (optional)
--no-auto-announce			Disable automatic track announcements (commands only)
--interval INTERVAL			Polling interval in seconds for auto-announce (default: 5)

The bot monitors what Apple's Music.app is playing and pulls track artist, track album, track duration, and player position. It uses that information to make announcements in defined Discord channels when tracks change.

There are a number of commands that authorized Discord users can use. Options:

 ==General commands== 
  !help       		Shows this message
  !solstice   		Solstice greeting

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

==Scoreboard options: keep track of whether things go smoothly or whether the forces of chaos leave their mark==
  !score      		Show the current scoreboard
  !cthulhu    		Award a point to Cthulhu for a mess-up
  !hometeam   		Award a point to the Home Team for smooth sailing
  !resetscore 		Reset the scoreboard

