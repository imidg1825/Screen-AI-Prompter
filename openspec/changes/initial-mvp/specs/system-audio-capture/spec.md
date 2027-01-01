# Spec Delta

## Purpose

Захватывает системный звук Windows во время созвона, чтобы суфлёр слышал речь собеседников независимо от конкретного приложения конференции.

## ADDED Requirements

### Requirement: WASAPI loopback capture of counterpart audio
After the user presses Start, the system SHALL capture counterpart speech from the Windows playback path using WASAPI Loopback, including audio played by Zoom, Yandex Telemost, a browser, or another application that uses the selected playback device.

#### Scenario: Capture from a conference application
- **WHEN** the user selects the playback device used by the conference, presses Start, and a counterpart speaks
- **THEN** the captured stream contains that counterpart speech from the system playback path

### Requirement: User-selected audio source
The user SHALL be able to choose the audio source before or while preparing a session. Capture SHALL use the selected source.

#### Scenario: Change source before start
- **WHEN** the user selects a different playback source in settings and then presses Start
- **THEN** capture uses the newly selected source

### Requirement: Capture only after explicit start
Listening SHALL remain off until the user presses Start. Stop SHALL forcibly end capture.

#### Scenario: No capture before start
- **WHEN** the application is running and the user has not pressed Start
- **THEN** the system does not capture conference audio

#### Scenario: Stop ends capture
- **WHEN** the user presses Stop during an active session
- **THEN** audio capture stops and does not continue in the background

### Requirement: Streaming capture without storing the whole call
Capture SHALL feed downstream processing as a stream. The MVP default path SHALL NOT wait until the entire call recording is accumulated before recognition can begin.

#### Scenario: Recognition can start while the call continues
- **WHEN** counterpart speech is being captured after Start
- **THEN** audio is forwarded for recognition incrementally, without first saving the full call as a completed recording

### Requirement: System audio handoff to recognition is verified
Captured system audio SHALL be the intended input to speech recognition. Whether a recognition candidate can accept that system audio SHALL be confirmed by verification. Success on the local microphone alone SHALL NOT count as proof. Capture of a browser test tab, HTMLMediaElement captureStream, or tab getDisplayMedia SHALL NOT count as WASAPI Loopback proof.

#### Scenario: Microphone-only recognition does not prove system-audio support
- **WHEN** a recognition candidate transcribes microphone speech but has not accepted captured system audio
- **THEN** system-audio recognition remains unverified for that candidate

#### Scenario: Test-tab audio does not prove WASAPI Loopback
- **WHEN** recognition succeeds only on audio captured from a browser test tab
- **THEN** WASAPI Loopback system capture remains unverified

### Requirement: Conference compatibility is confirmed by tests
The system is intended to work with common Windows conference clients and browsers. Compatibility with a named application SHALL be accepted only after a test on that application. Unverified applications SHALL NOT be listed as confirmed.

#### Scenario: Unverified client is not marked compatible
- **WHEN** a conference application has not been exercised in an acceptance run
- **THEN** project documentation does not claim that capture from that application is confirmed
