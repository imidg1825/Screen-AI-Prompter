# Spec Delta

## Purpose

Задаёт три режима записи сеанса: по умолчанию ничего не сохраняется, а текст или разговор пишутся только по явному выбору пользователя.

## ADDED Requirements

### Requirement: Default mode saves nothing after the session
The default mode SHALL be No recording. Audio and conversation text SHALL NOT be written to disk in this mode. Completed hints SHALL remain in application memory across Stop and Start until explicit clearing or process exit.

#### Scenario: End a default session without saved artifacts
- **WHEN** the user runs a session in No recording mode and then stops it
- **THEN** the product does not leave an audio file or transcript of that conversation on disk

### Requirement: Optional transcript recording
The user MAY explicitly choose Text recording. In that mode the system SHALL save the transcript to a user-selected local folder.

#### Scenario: Save transcript only after explicit choice
- **WHEN** the user selects Text recording, chooses a local folder, and starts recording
- **THEN** the transcript is written to that folder, and this does not happen unless the user selected this mode

### Requirement: Optional conversation recording
The user MAY explicitly choose Conversation recording. In that mode the system SHALL save audio and, if the user chooses, the transcript, to a user-selected local folder.

#### Scenario: Save call audio after explicit choice
- **WHEN** the user selects Conversation recording, chooses a local folder, and starts recording
- **THEN** call audio is written to that folder

### Requirement: Separate record control and visible REC indicator
Recording SHALL start and stop with a separate control from Start/Stop of listening. While recording is active, the interface SHALL show an explicit REC indicator.

#### Scenario: REC is visible only while recording
- **WHEN** the user starts recording with the dedicated control
- **THEN** the REC indicator is visible, and it disappears after the user stops recording

### Requirement: Full conversation recording checks both sides of audio
For full conversation recording the product SHALL separately verify capture of counterpart audio and of the user's own microphone. Recording SHALL occur only with the consent required from participants.

#### Scenario: Microphone capture is verified separately
- **WHEN** Conversation recording is prepared
- **THEN** the product checks counterpart-loopback capture and local microphone capture as separate conditions, and does not treat one successful check as proof of the other
