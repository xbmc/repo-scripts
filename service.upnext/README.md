[![GitHub release](https://img.shields.io/github/release/im85288/service.upnext.svg)](https://github.com/im85288/service.upnext/releases)
[![CI](https://github.com/im85288/service.upnext/workflows/CI/badge.svg)](https://github.com/im85288/service.upnext/actions?query=workflow:CI)
[![Codecov status](https://img.shields.io/codecov/c/github/im85288/service.upnext/master)](https://codecov.io/gh/im85288/service.upnext/branch/master)
[![License: GPLv2](https://img.shields.io/badge/License-GPLv2-yellow.svg)](https://opensource.org/licenses/GPL-2.0)
[![Contributors](https://img.shields.io/github/contributors/im85288/service.upnext.svg)](https://github.com/im85288/service.upnext/graphs/contributors)
[![Greptile: The War on Bugs](https://www.greptile.com/badge.svg)](https://www.greptile.com/?utm_source=oss_badge&utm_medium=readme&utm_campaign=greptile_for_open_source)

# Up Next - Proposes to play the next episode automatically

This Kodi add-on shows a Netflix-style notification for watching the next episode. After a few automatic iterations it asks the user if they are still watching.

A lot of existing add-ons already integrate with this service out-of-the-box.

## Settings
The add-on has various settings to fine-tune the experience, however the default settings should be fine for most. Each setting is explained in the help area at the bottom of Kodi's settings window.

  * Three popup styles: Fancy (the default) over the dimmed video, Classic, a bar across the top of the screen that leaves the video in view, or a compact Simple popup
  * Optional OK/Select access to playback controls alongside the next-episode popup. Press an arrow first to select Watch now or Close; press Up to return to playback-control focus. If Kodi hides the popup while controls are open, it is restored when the controls close. Normal episode-end advancement remains active.
  * With the optional arrow-seeking mode enabled, arrows seek the video while playback controls have focus. Use the Context Menu action to switch between playback focus and the popup buttons; on some remotes this is a long press of OK. The default arrow behavior is unchanged when the option is disabled.
  * The notification time can be adjusted (defaults to 30 seconds before the end)
  * A credits delay can advance early when the provider supplies a credits offset (disabled by default). Back cancels the countdown and keeps the current episode playing; Pause freezes it with the video.
  * Rewinding to before the popup's time closes an open popup. It comes back near the end, also when it was closed with Back, but not after Close
  * The default action can be configured, i.e. should it advance to the next episode (default) when the user does not respond, or stop
  * "Highlighted Close counts as pressed" (off by default): when the countdown ends while Close is highlighted, the next episode doesn't play, as if Close had been pressed. In a playlist, Kodi still plays the next item, unless Close is set to stop
  * "Stop at the end of a season" (off by default): no popup and no next episode when it belongs to a later season, even in Binge mode. Specials between the episodes don't count as a season's end. It doesn't apply to playlists, as Kodi plays their next item by itself
  * With "Enable on playlists", videos outside the library (e.g. files started with "Play from here") get the popup for the next playlist item
  * "Offer the next movie in a set" (off by default) shows the popup near the end of a library movie that belongs to a Kodi movie set, with the set's next movie in release order. Nothing starts by itself, whatever the play-next, Binge mode and credits settings say: the next movie only plays with Watch now, and with Close or Back the current one plays on to its end (unless Close is set to stop)
  * Library episodes left early with Watch Now or the credits delay are marked as watched (enabled by default)
  * The number of episodes to play automatically before asking the user if they are still there (defaults to 3 episodes)
  * "Skip intros automatically" and "Skip recaps automatically" (off by default) skip the ranges an add-on marks, without the Skip button. "Show a note before skipping" shows a note for 3 seconds first: OK skips at once, Back cancels and then offers to always play the intro of that show. "Shows that keep their intro" has the list, where a show can be removed again. "Play the first intro of a season" shows the Skip button for a season's first episode instead
  * Binge mode (off by default) turns on what a binge needs in one switch: intros and recaps are skipped (except the intros of shows that keep theirs), the next episode plays when nothing is selected, and playback moves on 10 seconds into the end credits (or after your own credits delay, if set). It overrides those settings while on and leaves them unchanged, so turning it off restores them. The "Are you still watching?" check still applies. Skipping and the credits timing need an add-on that marks those ranges (`skip_segments` and `notification_offset`); for other videos binge mode only plays the next episode at the end

> NOTE: The add-on settings are found in the Kodi add-ons section, in the *Services* category.

Credits autoplay uses the provider's absolute `notification_offset`; it does not detect credits from the video. Enable it only when those timestamps match the stream, as an early transition can skip post-credits scenes. Leave the delay at 0 to keep normal episode-end playback and use Next Episode to advance manually.

When the video plays from a Kodi playlist with a next item, Up Next plays that item, so the popup shows an add-on's `next_episode` only when it is that item: the same file as `play_url`, else the same season and episode (and show), else the same title. Otherwise, for example when the user changed the playlist after the add-on sent its data, the popup shows the playlist's next item, and an open popup follows changes to it.

For a movie, an add-on can send `current_movie` with the Kodi library's `movieid`, and `notification_offset` when it knows where the credits start, instead of the episode fields. Up Next finds the set's next movie itself and plays it from the library.

For [Addon Integration](https://github.com/im85288/service.upnext/wiki/Integration) and [Skinners](https://github.com/im85288/service.upnext/wiki/Skinners) see the [wiki](https://github.com/im85288/service.upnext/wiki)

## Releases

### v1.7.0 (2026-12-31)
- Show the popup when an add-on sends its data more than 5 seconds before its video starts, while the previous one still plays (@im85288)
- Don't use the previous video's skip times or next episode when switching within seconds of its add-on data arriving (@im85288)
- Mention the Classic style in the French, Italian and Simplified Chinese help of the popup style (@im85288)
- Fix the repeated "Kodi is not playing any file" errors in the log while nothing plays (@im85288)
- Give the settings for intros and recaps, the countdown length and "Are you still watching?" their own categories, so they are easier to find. Your settings stay as they are (@im85288)
- With "Skip intros automatically", optionally show a short note first, where Back cancels the skip and then offers to always play the intro of that show; and optionally play the first intro of a season (both off by default) (@im85288)

### v1.6.5 (2026-12-29)
- Don't use the previous video's skip times after switching to another video without stopping, which could show its Skip button or skip the start (@im85288)
- Don't offer the episode that is already playing after switching to an add-on's last episode without stopping (@im85288)
- Translate all remaining texts in 21 languages. Corrections by native speakers are welcome (@im85288)

### v1.6.4 (2026-12-29)
- Fix the next episode playing after Close or Back when the current video is the last of a playlist with several items (@im85288)
- Keep running, and use your own notification time, when an add-on sends a `notification_time` or `notification_offset` that isn't a number (@im85288)
- Close the popup when the video is rewound to before its time, and show it again near the end, also after closing it with Back (@im85288)
- Apply a change of "Include already watched episodes" from the next video on, instead of one viewing session later (@im85288)
- Fill in the popup when an add-on sends a rating that isn't a number, instead of leaving it empty (@im85288)
- Skip a recap or intro at the start of a video, and continue a partly watched next episode, about 4 seconds sooner (@im85288)

### v1.6.3 (2026-12-28)
- Show "Next Episode" in the popup instead of a playlist item's URL, and keep that URL out of the log, as it can hold a password or an access token (@im85288)
- Update Ukrainian translation (@33333oleg)

### v1.6.2 (2026-12-28)
- Keep file paths, artwork and add-on play data out of the log, as they can hold the password of a network share or an access token (@im85288)
- Fix Up Next not starting the next episode, and the "Are you still watching?" count starting over, when an episode ends earlier than expected with the popup open (@im85288)

### v1.6.1 (2026-12-28)
- Fix the Ukrainian help text of the Skip button setting showing in English (@im85288)

### v1.6.0 (2026-12-28)
- Offer the next movie in a Kodi movie set near the end of a library movie, with a new setting (off by default). It only plays when chosen (@im85288)
- Optionally treat a highlighted Close button as pressed when the countdown ends (@im85288)
- Optionally stop at the end of a season (@im85288)
- Fix the missing popup after going back to the previous video without stopping playback (@im85288)
- Add Ukrainian translation (@33333oleg)

### v1.5.1 (2026-12-20)
- Show the playlist's next item in the popup when it isn't the add-on's next episode, for example after the playlist changed since the add-on sent its data, and update an open popup when the playlist's next item changes. Reported by @Serph91P in #409 (@im85288)

### v1.5.0 (2026-12-03)
- Bring back the popup from before 1.4.0 as a third popup style, Classic: a bar across the top of the screen with the next episode's still, details and end time, which leaves the end of the episode in view. Requested by @level0dev in #404 (@im85288)
- Update Italian translation (@manthock)

### v1.4.1 (2026-11-24)
- Move the settings to Kodi's current settings format: shorter labels, with an explanation of each setting in the help area, which was always empty before; French labels shortened to match. Reported by @casebtwo (@im85288)
- Stop waiting as soon as Kodi shuts down while the popup is open, instead of Kodi waiting for the add-on (@im85288)
- Translate the new settings help texts into French and Simplified Chinese (@casebtwo, @wabisabi926)

### v1.4.0 (2026-11-15)
- Redesign the default Up Next and Still Watching popups: the video is dimmed behind the show's logo, the next episode with its facts and plot, and its still with the countdown, above the episode now finishing (@im85288)
- Add a Binge mode setting that skips intros and recaps, plays the next episode and moves on during the end credits, without changing those settings (@im85288)
- Load the Hindi translation (its folder was named in_hi, which Kodi doesn't read) and fix Romanian and Traditional Chinese label formatting (@im85288)
- Fix stopping playback on Kodi 22 leaving the stopped video's state behind (an error on every stop), reported by @disizleboss93 (@im85288)
- Fix the next episode not playing when an add-on opened the current one outside the playlist (with Player.Open, as TMDb Helper does), reported by @disizleboss93 (@im85288)
- Preview the popups in the developer options with a random episode from your library, since the old test art no longer loads (@im85288)
- Update French translation (@sch-Caseb)

### v1.3.7 (2026-11-10)
- Fix the service failing to start on Xbox (Kodi from the Microsoft Store), reported by @barlafuus83 (@im85288)
- Update Simplified Chinese translation (@wabisabi926)

### v1.3.6 (2026-11-04)
- Optionally seek with the arrow keys while the popup is open (with OK/Select playback controls on); the Context Menu action, a long press of OK on some remotes, switches between seeking and the popup buttons (@Drahy)
- Optionally pause the current video while an add-on starts the next episode, so the end of the episode isn't missed during a slow source search (off by default) (@notoco)
- Bring back an open popup that Kodi hid while the device was asleep (@Drahy)
- Complete the Czech translation, including the add-on summary and description (@Drahy)
- Update Polish translation (@notoco)

### v1.3.5 (2026-11-03)
- Continue a partly watched next library episode from where it was left, instead of from the start (setting on by default; idea from MoojMidge's fork) (@im85288)
- Show the countdown in minutes and seconds when the popup opens more than a minute before it acts (e.g. from an add-on's or the credits' timing), and spread the simple popup's ring over the whole countdown, instead of showing no time until the last minute (@im85288)
- Follow Kodi's "Show information for unwatched items" setting in the popup: hide the plot and/or picture of an unwatched next episode when Kodi hides them (@im85288)
- Fall back to season art, or to add-on art without the tvshow. prefix, when the show has no fanart, landscape, poster, clearart or clearlogo (@im85288)

### v1.3.4 (2026-11-03)
- Update Simplified Chinese translation (@wabisabi926)

### v1.3.3 (2026-11-02)
- With "Enable on playlists" on, show the popup for videos that aren't library episodes when they play from a playlist with a next item, e.g. files started with "Play from here" (@im85288)
- Mark a library episode as watched, and clear its resume point, when Watch Now or the credits delay moves on before Kodi counts it as watched (optional, on by default) (@im85288)
- Read settings from one cached copy, reloaded when they change, instead of loading them from disk several times a second during playback (@im85288)
- Allow notification times of up to 300 seconds before the end, for episodes with long credits (@notoco)
- Update the Polish translation, and shorten labels that didn't fit in the settings dialog (@notoco)

### v1.3.2 (2026-11-01)
- Optionally ask whether playback should continue after a chosen amount of active viewing time or during the bedtime window, from the configured time until 06:00, at the next episode transition. Recheck limits while the next-episode popup is open and preserve the timer through sleep, including delayed sleep notifications. Time spent paused, buffering or seeking does not count; confirming the prompt resets the viewing timer and acknowledges bedtime for that night within the current playback session. Both options are disabled by default (@Drahy)

### v1.3.1 (2026-11-01)
- Optionally let OK/Select open Kodi's playback controls alongside the next-episode popup in both styles, including existing skin overrides. Arrow navigation enters its normal buttons, and Up returns to playback-control focus. Restore a popup hidden by Kodi after the playback controls close; preserve normal episode-end advancement, Stop, Back and Still Watching behavior (@Drahy)
- Fix the popup not appearing for an episode an add-on starts with Player.play, when Kodi briefly reported it with the previous episode's position and duration (@im85288)
- Update Simplified Chinese translation (@wabisabi926)

### v1.3.0 (2026-10-24)
- Show a Skip intro / Skip recap button when an add-on marks those ranges in a new `skip_segments` field of `upnext_data`, with optional automatic skipping (@im85288)
- Faster popups for library episodes, especially for long-running shows, and cheaper logging (@im85288)
- Keep the service running when an episode's metadata is incomplete or the player isn't ready, instead of stopping Up Next until Kodi restarts (@im85288)
- Clear the `service.upnext.dialog` window property when the popup closes because playback stopped or changed, so skins no longer see it as still open (@im85288)

### v1.2.3 (2026-10-21)
- Close the popup when another episode starts while it is open, so its countdown can no longer skip into the next episode of the old one (@im85288)

### v1.2.2 (2026-10-21)
- Optionally advance during provider-supplied credits after a configurable delay, show the actual countdown and Back cancellation hint in both popup styles, and preserve normal episode-end playback when credits metadata is unavailable (@Drahy)
- Keep tracking an episode that started while the previous popup was open, so it still gets its own prompt (@im85288)

### v1.2.1 (2026-10-20)
- Fix the popup failing to fill in when an add-on sends a partial or missing first-aired date (@im85288)
- Add Simplified Chinese translation (@wabisabi926)

### v1.2.0 (2026-10-20)
- Drop support for Kodi 18 (Leia); Up Next now requires Kodi 19 (Matrix) or later (@im85288)
- Remove Python 2 compatibility code, and fix looking up a TV show by title on Python 3 (@im85288)
- Use gender-neutral wording in the description (@wedebe)
- Fix empty GitHub release notes and add a manual Kodi submission workflow (@im85288)

### v1.1.10 (2026-10-20)
- Stop playback once after closing the popup and preserve playback started while it was open (@Drahy)
- Back dismisses the Up Next and Still Watching prompts without stopping the video (@Drahy)
- Restore next-episode tracking, metadata and the Still Watching count after sleep, and keep tracking through temporary player errors (@Drahy)
- Fix potential loss of queue state due to pre-emptive queue reset (@MoojMidge)
- Workaround for Trakt playlist monitoring (@MoojMidge)
- Use localised date in popups (@MoojMidge)
- Use Python 2 compatible super() call in monitor (@rainman74)
- Update Finnish translation (@olavinto)
- Update Spanish add-on description (@roliverosc)
- Update CI workflows (@MoojMidge, @im85288)

### v1.1.9 (2023-05-10)
- Fix handling of non-ASCII filenames for Kodi18 (@MoojMidge)
- Fix failing ci workflow (@MoojMidge)
- Update Swedish translation (@Sopor)
- Explicitly set sonarcloud coverage path (@MoojMidge)
- Fix error when kodi is not playing video any longer (@AnonTester)

### v1.1.8 (2022-09-13)
- Never ask if Still Watching? if playedInARow is 0 (@MoojMidge)
- Still Watching? checks number of plays not number+1 (@MoojMidge)

### v1.1.7 (2022-09-03)
- Update check for filename of multi-part episodes (@MoojMidge)
- Check for physical disc or disc image being played (@MoojMidge)
- Translation update to Russian (@ArtyIF)
- Fix CI workflow (@MoojMidge)

### v1.1.6 (2022-03-07)
- Fix for missing mediatype video info with addon video content (@MoojMidge)
- Translation updates to Croatian, Japanese, Korean, Swedish and Finnish (@dsardelic, @Thunderbird2086, @Sopor, @Dis90)
- New translation for Taiwanese Mandarin (@JuenTingShie)
- Use onAVStarted instead of onPlayBackStarted (@MoojMidge)
- Fix for Kodi not using the video player/playlist to play videos (@MoojMidge)
- Fixes misalignment of system.time and endtime (@jojobrogess)

### v1.1.5 (2021-02-21)
- Fix playlists to work with non-library content (@MoojMidge)
- Fix to prevent unwanted playback when using playlist queueing method (@MoojMidge)
- New translation for Finnish (@Dis90)

### v1.1.4 (2020-12-03)
- Fix problem causing pop-up to not appear (@MoojMidge)
- Translation updates to Romanian, Russian and Spanish (@tmihai20, @vlmaksime, @roliverosc)

### v1.1.3 (2020-10-14)
- Enable customPlayTime by default (@dagwieers)
- Do not seek to the end before playing next episode (@dagwieers)
- Add Kodi v17 compatibility (@dagwieers)
- Fix logging on Kodi v19 (Matrix) after recent breakage (@MoojMidge)
- Enqueue the next episode in the playlist (@MoojMidge)
- Translation updates to German (@tweimer)

### v1.1.2 (2020-06-22)
- Small bugfix release (@im85288)
- Translation updates to Japanese and Korean (@Thunderbird2086)

### v1.1.1 (2020-06-21)
- Avoid conflict with external players (@BrutuZ)
- Restore "Ignore Playlist" option (@BrutuZ)
- Fix a known Kodi bug related to displaying hours (@Maven85)
- Improvements to endtime visualization (@dagwieers)
- New translations for Hindi and Romanian (@tahirdon, @tmihai20)
- Translation updates to Hungarian and Spanish (@frodo19, @roliverosc)

### v1.1.0 (2020-01-17)
- Add notification_offset for Netflix add-on (@CastagnaIT)
- Fix various runtime exceptions (@thebertster)
- Implement new settings (@dagwieers)
- Implement new developer mode (@dagwieers)
- Show current time and next endtime in notification (@dagwieers)
- New translations for Brazilian, Czech, Greek, Japanese, Korean (@mediabrasiltv, @svetlemodry, @Twilight0, @Thunderbird2086)
- New translations for Russian, Slovak, Spanish, Swedish (@vlmaksime, @matejmosko, @sagatxxx, @Sopor)
- Translation updates to Croatian, French, German, Hungarian, Italian, Polish (@arvvoid, @zecakeh, @tweimer, @frodo19, @EffeF, @notoco)

### v1.0.7 (2019-12-03)
- Add Up Next in the program add-on section (@dagwieers)
- Update add-on icon to use black background (@dagwieers)
- Fix 24-hour format based on Kodi setting (@dagwieers)
- New translations for Croatian (@arvvoid)
- Translation updates to French, Hungarian, Italian and Polish (@mediaminister, @frodo19, @EffeF, @notoco)

### v1.0.6 (2019-11-26)
- Implement base64 encoding to support newer AddonSignals (@dagwieers)
- Fixes to Python 3.5 support (@anxdpanic)
- Add SPDX identifier for license (@dagwieers)
- Translation updates to German (@tweimer)

### v1.0.5 (2019-11-19)
- Translation fixes (@dagwieers)

### v1.0.4 (2019-11-19)
- Automatic stop playing as option (@notoco)
- Fix exception when add-on is exited (@dagwieers)
- Fix playlist logic (@mediaminister)
- Add support for Python 3 and Kodi v19 (@mediaminister)
- Introduce "Close" button when configured in settings (@dagwieers)
- Add support for a Back-button action to dismiss Up Next pop-up (@dagwieers)
- Always reset state when playback finishes (@mediaminister)
- Various code improvements and fixes (@dagwieers, @mediaminister)
- New translations for Dutch (@dagwieers)
- Translation updates to German (@semool, @beatmasterRS)

### v1.0.3 (2019-07-30)
- Disable tracking for non episode (@angelblue05)

### v1.0.2 (2019-07-24)
- Add JSONRPC method (@angelblue05)
- Add priority to existing playlist (@angelblue05)
- Add endtime prop (@angelblue05)
- Remove enablePlaylist setting (@angelblue05)
