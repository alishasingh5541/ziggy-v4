# Native Ziggy V3

[V3 tracking, test results and rollback](../../NATIVEZIGGY-V3.md) · [Earlier V2 features](../../NATIVEZIGGY-V2.md)

The standard release uses port 8770. The dedicated Ziggy account starts it automatically. For manual testing from another account, sign out of Ziggy first. The releases share the local speech port and only one can use Reachy at a time.

For a manual session, open [Start Native Ziggy](../../Start-Reachy-Local.command) once with Reachy powered and connected by Ethernet. Leave the launcher window open. Keep the phone conversation app and earlier Ziggy sessions closed. This starts the microphone, camera, local safety checks and reminders. Use [Stop Native Ziggy](../../Stop-Reachy-Local.command) or Control-C in the manual launcher window to end the trial. Closing the dashboard leaves the session running.

Use the [home dashboard](http://127.0.0.1:8770/record-room) for video, the transcript, the microphone switch, typed questions, reading, profile, reminders and safety controls. [Reachy Talk](http://127.0.0.1:8770/) shares the connection. If a phone app takes over the robot, the Mac waits until it is released. During a handoff, local replies and monitoring can be unavailable.

[Explore the application services and four workflows](architecture.html) · Local services, safety decisions, data storage and optional public lookups.

### Bedroom startup and Mac sleep

The dedicated account launches V3 and opens the [local dashboard](http://127.0.0.1:8770/record-room) in Chrome after login. Closing the window leaves the camera, voice, safety checks and reminders running.

The launcher listens for [macOS wake notifications](https://developer.apple.com/documentation/AppKit/NSWorkspace/didWakeNotification). It checks fresh microphone samples, speaker transport, a reply to a local speech connection ping, the reminder scheduler, a new camera frame and a completed visual review. Existing stream repair gets 18 seconds to recover before Ziggy restarts its local processes and checks again. A restart can repeat the greeting. Monitoring is unavailable during system sleep and may be interrupted during recovery. Reachy can still track a face independently. Verify that the latest review time is advancing.

Wake recovery keeps the current session's mute, monitoring and following choices. It carries forward an unresolved check-in without saving audio, pictures or transcripts for recovery. Choosing **Put Reachy to sleep** keeps the robot parked through Mac wake until you choose **Wake Reachy**.

### Speaking, waiting and private reminders

- **After “I'm okay”.** If Ziggy still sees the person down, it asks once more after about a minute, then after 10 minutes, then every 20 minutes until they are up. Someone resting in bed is asked only the first time. This needs the camera on and a recent view of the person.
- **Slow answers.** Ziggy says “Looking now” when a room search, a page or a lookup will take a while, and speaks again about every 12 seconds.
- **How Ziggy speaks.** “Slower”, “faster”, “normal speed”, “louder”, “quieter” and “say that again” work without a name. The pace is kept across restarts. The robot keeps its own volume, and “quieter” stops at 40 out of 100.
- **Private reminders.** Say “Set a private reminder to …” or “Make the pharmacy reminder private”, or tick Private in the dashboard. Ziggy then says only “you have a reminder”. Ask “Ziggy, what's my reminder?” within an hour to hear it. “What are my reminders?” still reads everything aloud. A version of Ziggy from before this feature cannot load a profile that holds a private reminder.

### Who decides what

The models say what was meant or seen. Python decides what may happen and carries it out.

- **Answers to “Are you okay?”** Plain phrases and calls for help are matched at once. Gemma reads any other answer. Python accepts its “okay” only within 30 seconds of a question that was played, never after a request for help, and still asks again if the person stays down.
- **Whether someone is still down.** The vision model reports posture and surface with each review. Python keeps the timing. It reads the model's sentence for words only if those two answers are missing.
- **Requests about Ziggy.** Gemma picks one fixed action: camera on, status, abilities, pace, volume or repeat. Turning the camera on still needs the name, and the reply reports what really happened.
- **Volume.** Reachy's own volume tool stays available to Gemma, no lower than 40 and never for the microphone.

Check the installed Gemma on sample phrases with `.venv/bin/python -Bs check_understanding.py`. Close the live session first.

### Medication questions

Ask “What are my reminders?” to hear upcoming one-time and repeating reminders. “What are my daily reminders?” selects only daily entries. To add a reminder, say “Remind me to return the books tomorrow at seven PM.” Listen to the proposed time, date and task and confirm one edit at a time. The [V2 home trial](../../NATIVEZIGGY-V2.md) lists the available schedules.

Asking what to take for a symptom should lead to a referral to a clinician or pharmacist. A saved reminder is never evidence of suitability. Ziggy uses a local check before profile access and asks the conversation model to recognize indirect advice requests. This is a prototype. Speech recognition and intent selection can still be wrong.

### Camera recovery

Reachy's onboard face tracker and the Mac's safety reviews use different paths. The head can keep moving during a video outage. Check the time of the last completed review on the dashboard.

The Mac uses the direct Ethernet address for both signaling and media. It samples decoded pictures before frame-rate conversion and keeps just the newest one for the next sample. With no new input it requests a full frame after 0.8 seconds. After 1.35 seconds it can open one additional receiver for the same producer. The receiver discards incoming audio, has no microphone output or motor controls, and closes when the main feed is stable again. Normal sampling stays at approximately two pictures a second. On recovery, four new pictures start the next review. An existing safety check-in stays open until answered or escalated.

After two seconds without a usable picture the dashboard reports an interruption. After five seconds Ziggy queues one spoken warning when the conversation and any check-in allow it. If the robot is disconnected or the speaker path is down, a spoken warning may be impossible. Neither receiver can see events that happened during a complete loss of video. These are prototype checks. Alerts stay local.

Run these from this directory with the physical robot asleep. Both exercises use a generated 720p stream, synthetic silence and a local Gemma observer. All network endpoints belong to the test on this Mac.

    client-env/bin/python -Bs check_camera.py --observer
    client-env/bin/python -Bs check_camera.py --observer --seconds 36 --unavailable

In the first exercise the primary video stops for 19 seconds. In the second the replacement is also unavailable. The checks cover the first fresh batch after recovery and the return to the main feed. Actual camera delivery, movement and audio require a separate supervised test with the robot.

### Room controls

**Follow speaker** now uses Reachy Mini Wireless’s [onboard face tracker](https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/examples/head_tracking.md). The dashboard shows **Reachy onboard** when using this controller. After the robot acknowledges the request, the dashboard distinguishes looking for a face from actually following one. With multiple people visible it may follow the closest face. It cannot identify a speaker by voice.

**Keep the first trial at eye level.** Reachy owns following and speech gestures. A fast or steep downward dip can trigger one correction from the Mac. Ziggy briefly resets the old aim and requests full tracking again immediately. There is no side-to-side limit during following or wait for a higher face. This response can miss a fast dip. Avoid floor tests and stop following if the head approaches the housing.

The Mac sends mode changes over the wired link. Reachy’s controller calculates gaze and speech gestures locally. For a normal answer Ziggy also requests a brief antenna acknowledgment, followed by a return to rest. The Conversation App on the Mac cannot send a second stream of head positions. The Mac’s video observer continues independently.

**Read a letter** pauses audio gestures, holds the current view and both antennas, and pauses face tracking. The client waits for acknowledgments before checking fresh joint positions. When Reachy declines the pause, Ziggy explains the problem and skips the photo. Motion stays paused during capture and the spoken summary. Following resumes only when permitted by the switch, microphone, monitoring, camera tasks, safety status and robot availability.

Ask “Can you help me find my white pillow?” or “Look around the room.” Local Gemma interprets the request. Reachy's onboard controller levels the head, turns left and right using its standard 40° look poses, and returns to center. Ziggy collects a fresh picture after each direction settles. Gemma compares the pictures together and describes the location using visible landmarks from Reachy's perspective. The camera turns with the head, so the observer can temporarily lose sight of someone. Visual safety reviews continue and a check-in takes priority over the next turn.

Under **Model setup**, use **Video observer**, **Conversation model** and **Speech recognizer** to choose from compatible models installed in the active Mac account. **Apply models** briefly disconnects Reachy and starts a fresh session. The launcher saves the choice after a successful startup. If an alternate model fails during startup it retries with Gemma and Parakeet. The selectors do not download weights.

**Voice standby** starts with “Ziggy, go to sleep.” Reachy rests its head. Conversation, camera reviews and visual fall checks pause. The microphone continues listening locally for wake and help, and reminders continue. Say “Ziggy, wake up” or select **Resume conversation**. Previously enabled video resumes after the head is upright. A manually paused camera stays paused.

**Put Reachy to sleep** in the dashboard header parks the head, releases the microphone and camera, and suspends reminders and safety monitoring. The Mac keeps a local wake page at the same address. Use **Wake Reachy** there to start again with the previous monitoring and mute choices. A check-in or active camera request must finish before changing models or sleeping. Sleep is for this session. A fresh launch uses the usual startup settings.

## Test from a chair

1. Listen for “Hello, I'm Ziggy. I'm here to help you.” Check the dashboard for recent visual reviews.
2. Ask “What’s two plus three?” Then ask “And if I add two more?” No wake phrase is required. Try interrupting a longer answer. Verify that the next question gets a reply.
3. Ask about local weather. A live public lookup requires the optional Gemini setting and the city saved in this account. Try a Spanish question and then switch back to English. Check that conversation follows the language you use.
4. Hold a non-sensitive letter in the preview, then ask “Read this letter” or press **Read a letter**. Check that the head and antennas stay still and that Ziggy gives a short summary after reviewing the entire image. Verify the sender, action and any deadline. Put the page down and ask “Who was it sent to?” and “When is it due?” A fresh photo requires a new read request. Say “Forget this letter” to clear the saved page. The dashboard also lets you inspect the exact photo for 30 seconds. A safety check takes priority.
5. Ask “What are my daily reminders?” Compare the times with the active profile. A temporary reminder can be scheduled for a few minutes ahead. Delete the temporary entry after checking it.
6. Use the dashboard’s simulated fall while seated. Answer “Yes, I’m fine” during the prompt. Check for *No open check-in*. Repeat using “Estoy bien.” Then ask another ordinary question.
7. Simulate another check and ask for help. A local test alert should appear. Acknowledge it. An unanswered check can also cause a follow-up and a local alert. This prototype cannot place an emergency call.
8. Put a familiar object to one side and ask Ziggy to find it. Check for a sweep to both sides, a return to center and a correct landmark. Move the object to the other side and try again. Ask about something absent. Check that speaker following resumes only if it was on before the scan.
9. Choose two installed models and apply the selection. Check both menus after reconnection and restore Gemma 4 12B for both roles to repeat the usual trial.
10. Select **Put Reachy to sleep**. Wait for the head to lower and for the wake page to appear. Wake Reachy and verify the greeting, the live camera and another conversation.

After the updated login package is installed, stop the manual session and restart the Mac when convenient. Leave Reachy powered for this test. Verify the greeting, saved profile, conversation, document reading, reminders, safety check-ins and object finding on the dedicated account.

## What runs where

- Pollen's Conversation App handles conversation, turn-taking, tools, playback and movements. The local speech service uses Silero VAD and the selected recognizer. Parakeet v3 is the default. Whisper Small offers automatic language selection and a dedicated Hindi option. By default Gemma handles the conversation and a separate Gemma process reviews the camera stream. The two processes share the Mac's GPU. Text history can reuse a bounded in-memory prefix cache for that conversation.
- The everyday profile speaks US English by default and teaches languages only on request. The speech handler uses the Hugging Face streaming and cancellation interface with a persistent macOS voice for playback. Samantha is the English voice. The optional Qwen speech weights remain on disk. The active handler skips loading them. Voice output is rendered to memory, with a temporary local audio file as a fallback. A missing offline emotion pack is excluded from available tools.
- For a letter Ziggy holds the current head and antenna positions. It checks joint stability before and after sampling a short burst from the same wired decoder. It selects one sharp, full-color frame. The 1280 × 720 feed is transferred locally using lossless PNG. Larger inputs exceeding the byte limit can use high-quality JPEG. If the decoder tap is unavailable a fresh preview JPEG can be used. The reader skips page detection, rotation, cropping and OCR. Gemma still applies its own image processing. Put the page in view first and fill the frame where possible.
- Gemma 4 uses up to 1,120 visual tokens for the letter and questions about it. This gives small print more detail while leaving the camera resolution, video observer and regular conversation settings unchanged. The [prompts](page_reader.py) ask for the sender, main point, any requested action and relevant dates in one or two short sentences. The first summary omits recipient names. On request, Gemma checks the original image for all legible recipients. The prompts exclude account numbers, personal identifiers and addresses. Verify important details against the original.
- The search target stays in the conversation process. A request like “I lost my glasses. Can you find them?” uses the item named in that turn. An ambiguous reference prompts a clarification. Search photos stay in memory for that request. Each photo carries its own direction. Missing views are disclosed, while a stalled motor or lost controller ownership stops further commands.
- Ziggy finishes the summary before speaking. It discards incomplete output. If the image is unclear, try moving the page closer or improving lighting. Ordinary conversation keeps its existing streaming voice.
- After a successful reading, the selected photo stays in session memory for up to five minutes. Ask “Who sent it?” or “What does it mean?” for a follow-up. Say “Forget this letter” to clear the photo or “Read the letter again” to take a new one. The local transcript can still contain spoken text.
- New visual safety samples pause for up to eight seconds during capture. A hazard visible only during this gap could be missed. The observer resumes with fresh frames even while the reader is waiting for a late page or speaking. An existing incident takes priority. A spoken request for help can interrupt a read when the microphone is on.
- Gemma reviews movement in time order. After an all-clear, it can identify the same person sitting up or rising steadily. Python checks that the answer belongs to this incident, that the images are recent and that the model reported no new danger. Once the person stands, the earlier answer cannot suppress a later fall. The local history holds up to 32 changes of posture, support and incident. A camera pause resets it.
- If the observer returns only the input record with no decision, Native Ziggy asks it to inspect the same images once more. The retry keeps the original timestamps and incident. A second invalid response reports a failed review. Normal decisions stay on the single-pass path.
- A direct reassurance resolves the current incident and covers footage captured through the reply. The observer checks that the same resting posture continues before withholding a duplicate question. The comparison uses a small in-memory view and accounts for small camera shifts when the observer agrees the event is continuing. A stable seated or crouched posture on the same floor can continue the answered incident when the image and observer agree. Missing images trigger faster capture retries. Speech and controls travel independently of camera reads. During an open check, Ziggy defers unrelated conversation and explains the pause once. A translation question cannot resolve the check. Resume the conversation after a direct response. A new descent, signs of distress, another person or a loss of visual continuity can prompt a new check. A first sighting of someone on the floor can still warrant a check. There is no blanket time period during which danger is ignored.
- Spoken schedule questions read the saved profile in the active account. A voice edit needs an explicit confirmation after the proposed change plays. The dashboard refreshes the saved schedule and flags conflicts with unsaved edits. A safety check can preempt a reminder and cancel pending confirmation.
- Direct commands and safety replies use local services first. Gemma interprets ambiguous questions. For a public request it can identify a category, a spoken city and a request for downtown or opening hours. Python checks those fields, takes the date from the question and constructs a limited public search. An explicit city overrides the saved city. The last verified public topic expires after 90 seconds or a change of subject. The model cannot send arbitrary search text, dismiss an incident or write a reminder through this interface.
- The optional Gemini connection uses a public topic, location and date. The lookup does not attach room video, microphone audio, profile contents or conversation history. Model instructions limit personal medical, tax and financial advice. This experimental version has not been clinically validated.

## Startup and rollback

Use [Stop V3](../../Stop-Reachy-Local.command) and wait for the launcher to exit. To return to V2, open `Start-Reachy-Local.command` from the original `vlm-nativeziggy-v2` folder. Profile changes made in V3 stay in V3. The V3 trial requires no login installer, controller changes or reboot.

## Developer verification

Use `.venv/bin/python -Bs check_room.py` for local Gemma routing, rearranged room scenes and missing items. Add `--room` to `check_session.py` to exercise spoken requests, capture, model inference and tracking recovery. The simulated motors skip travel time.

Run `client-env/bin/python -Bs check_onboard.py` from this directory. It runs the installed Reachy routes and backend with simulated face detections and motor output. Run the unit tests with `../../vlm/.venv/bin/python -Bs -m unittest discover` and check the controls with `node test_dashboard.js`. The former Mac detector and tracker are only used by offline comparison fixtures. The wired client has no local tracker fallback. A failed command appears in the dashboard.

The regression suite can check the commands and the pause sequence. Only a supervised trial can verify real tracking, framing and clearance.

Use `vlm/.venv/bin/python -B experiments/reachy-official/check_capture.py` to exercise five generated pages through the installed camera libraries and Gemma. It uses a local GStreamer source with a 720p preview. The larger inputs are simulated. Use `check_session.py --long-read` to verify a complete spoken summary and the final instruction on a longer page without sending sound to a speaker.

From the worktree, run `vlm/.venv/bin/python -B experiments/reachy-official/check_session.py` for a silent conversation with synthetic inputs. The test uses the real local models and the Conversation App's playback clock. Add `--cycles 2` to test waiting ten seconds for the page and resuming visual checks before the page arrives. It never opens Reachy. Use `check_pages.py` for generated print and handwriting-style samples. Run `check_replay.py FOLDER REPORT.json --hold 12` with the local side-by-side URFD exports to replay the RGB half at two frames per second. The hold repeats the final frame to test duplicate checks. To check the complete path, run `check_session.py --fall-clip FOLDER/fall-01-cam0.mp4` with the same interpreter. This adds a video-triggered check-in, an overlapping spoken reply, and two follow-up questions while Ziggy keeps seeing the last frame. Timing runs from clip start to the controller prompt. Neither a frozen frame nor a synthetic speech recording measures conditions in a real bedroom.
