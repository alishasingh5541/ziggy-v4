# Native Ziggy V2 home trial

V2 starts from the locked `nativeziggy-v1` release at `9480ceb`. The two builds have separate files and environments. V2 starts with a private copy of Alisha’s saved profile and optional Gemini settings. Later edits stay in the trial folder. Only one can control Reachy at a time. The Mac’s automatic login still runs V1 until a dedicated upgrade is chosen.

## Start and stop the trial

1. Finish any safety check-in. If the dedicated Ziggy account is running V1, sign out of that account. Switching users alone can leave V1 running.
2. On Alisha’s account, keep Reachy powered on and connected over Ethernet. Close the phone’s conversation session. Open [Start Reachy Local](Start-Reachy-Local.command) in the V2 folder.
3. Wait for the greeting and open [the dashboard](http://127.0.0.1:8768/record-room). Check that the top panel says **Native Ziggy V2**. V1 uses the same address.
4. To finish, use [Stop Reachy Local](Stop-Reachy-Local.command) in this folder. Sign back in to the dedicated Ziggy account for V1. Changes to the trial profile stay in this account.

## Pick a speech recognizer

In **Model setup → Speech recognizer**, choose an installed option and click **Apply models**. Wait for the restart. Conversation and monitoring pause during the switch. A successful selection is saved locally. The video and conversation models remain separate choices.

| Choice | When to use it |
| --- | --- |
| Parakeet v3 | The V1 default for English and Spanish. |
| Whisper Small · Auto | Detects the language of each utterance, including Hindi. Short replies can be hard to identify. |
| Whisper Small · Hindi | For Hindi conversation. This keeps the recognizer in Hindi even if a phrase sounds English. |

For the first home test, start with Parakeet. Use Whisper Auto if you switch languages and Whisper Hindi for a Hindi-only test. The recognizer converts sound to text on this Mac. Gemma still handles conversation and visual questions. The local Hindi voice is Lekha. The profile’s reminder language is a separate setting. No model downloads are triggered by the selector. Speech stays local. Optional public lookups use the existing Gemini setting.

## Try the four changes

**1. Set a reminder by voice.** Say “Remind me to call my sister tomorrow at five PM.” Listen for the task, date and time. If the details sound right, say “Yes” when Ziggy finishes. Check **Profile, location & reminders**. Try moving the reminder to eight, then say “Actually, make it nine PM.” Confirm the revised time. Ask to delete the reminder, decline once and check that the entry stays. Ask again and confirm removal.

| Schedule | Example |
| --- | --- |
| Once | “Remind me to return the books on January 11 at 6:30 PM.” A time alone means its next occurrence. |
| After a delay | “Remind me to check the oven in ten minutes.” Ziggy reads the resulting date and time to the minute. |
| Daily | “Remind me to water the roses every day at seven PM.” |
| Weekly | “Remind me to call home on Tuesdays and Thursdays at nine AM.” Weekdays and weekends also work. |
| Monthly or yearly | “Remind me to check the filter every month on the 15th at five PM.” Months without the chosen day are skipped. |
| Fixed intervals | “Remind me to stretch every two hours.” Listen for the first date and time as well as the interval. |

Ask “What are my reminders?” for the whole upcoming schedule or “What's my next reminder?” for the next entry. Times use the profile's time zone. Each voice edit changes one reminder. The dashboard can hold 20 entries, including past one-time entries. Remove an old one if the profile fills up. Reminders run during voice standby. A reminder counts as given only after its words were played. Until then Ziggy offers it again each minute for half an hour, also after a restart, and says when it is late. After full sleep, power loss or a stopped app, a reminder more than half an hour old is not spoken. Ziggy says once which reminders it was not able to give.

A confirmation applies to one proposal for 45 seconds. Interrupting the readback, changing topics, an open safety check or a newer dashboard edit can invalidate a proposal. A failed verification calls for checking the saved schedule. Unsaved browser edits remain visible until you choose to reload. Reminder wording is separate from advice about taking medicine or changing a dose.

**2. Ask for help out of view.** Stay seated and use **Pause video monitoring** to test the microphone without staging a fall. Speak naturally. Try “Call for help,” “Please get somebody over here, I’m stuck on the floor,” or “मदद के लिए किसी को बुलाओ।” For Hindi or mixed speech, use Whisper Auto.

Expect one **simulated** alert with a spoken announcement. A second request should confirm that the alert is active. No outside call or notification is sent. Clear the test with “I’m okay” or the dashboard control and resume monitoring. With video and **Follow speaker** enabled, try a separate seated test using **Simulate possible fall**. Reachy should keep tracking during the check and resume speech gestures after the all-clear. A document capture or voice standby still pauses motion. “Help me find my glasses” should still start an object search.

**3. Test Hindi.** With Parakeet or Whisper Auto, hold up a non-sensitive letter and say “Ziggy, can you read this letter in Hindi?” Ziggy should give a short Hindi summary. Lower the page and ask “What is the deadline on that letter in Hindi?” A follow-up uses the same temporary photo. You can ask to switch languages without showing the page again.

For spoken Hindi, select Whisper Hindi, wait for the restart and ask “मेरे रिमाइंडर क्या हैं?” Compare the transcript and the answer with the saved list. Try “ज़िग्गी सो जाओ” and “ज़िग्गी जाग जाओ”. Use **Simulate possible fall** while seated to test “मैं ठीक हूँ”. A short reassurance was sometimes misheard in offline testing. If the check stays open, use **I’m okay** on the dashboard. Test with a Hindi speaker before relying on natural conversation.

**4. Ask for quiet.** Say “Ziggy, go to sleep.” Wait for the quiet confirmation and **Voice standby** on the dashboard. This pauses conversation and tracking while keeping local wake and help available. An open safety check takes priority. Ask a casual question, then say “Ziggy, wake up.” Once awake you can speak normally without a wake word.

| State | What stays active | How to resume |
| --- | --- | --- |
| Voice standby | The microphone listens locally for wake, help and safety replies. Conversation and tracking pause. Safety checks and reminders retain their current settings. | Say “Ziggy, wake up” or use **Resume conversation**. |
| Microphone muted | Spoken commands are unavailable. | Unmute on the dashboard. |
| **Put Reachy to sleep** on the dashboard | Full rest disconnects Reachy and stops microphone, video, checks and reminders. | Use the dashboard’s wake button. |
| Mac asleep or without power | The local speech software cannot hear a wake phrase. | Wake the Mac or restore power. |

This prototype simulates emergency alerts on the Mac. It does not contact a caregiver or emergency services.

## How V2 works

The local speech service runs Silero and the selected recognizer. Voice standby filters ordinary transcripts before they reach conversation history, the dashboard or public tools. During a safety check, the existing safety controller gets the reply first. Direct help requests do not wait for a visual detection.

Clear phrases go straight to the safety controller. For possible distress expressed in other words, the local conversation model interprets the final microphone transcript. It receives no letter image, room frames, personal profile or chat history for this decision. An unclear result can prompt a spoken request to repeat while awake. The controller accepts only a fresh request, prevents duplicate alerts and leaves an open alert in place until it is cleared. Speech recognition can still miss or distort a request. Ziggy is a prototype and cannot summon real help.

Gemma extracts one proposed calendar change. Ziggy resolves dates against the local profile clock, checks that the schedule is valid and holds the proposal in memory. The client tracks completed playback, and the service waits for the final speech revision. The observer checks the saved profile version and current incident state, saves through the existing care store and verifies the written record. The dashboard checks the version and reloads the schedule when it changes. The voice edit commands are confined to the application’s private connections.

The simulated sessions use a temporary profile, generated speech, a camera substitute and local models. They send no motor commands and make no cloud lookups. The spoken bilingual checks, recorded fall replay and generated page are useful regression checks. Home testing is still needed for the room’s acoustics, the physical head, the camera and everyday Hindi speech.
