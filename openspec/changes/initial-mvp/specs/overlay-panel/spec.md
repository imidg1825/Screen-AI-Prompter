# Spec Delta

## Purpose

Даёт пользователю компактную плавающую панель поверх созвона: распознанный вопрос, потоковый ответ, состояние сеанса и управление без вмешательства в конференцию.

## ADDED Requirements

### Requirement: Single Windows desktop entry point
The Windows desktop SHALL have one shortcut named «Экранный суфлёр» with the application icon. It SHALL open a compact topmost panel on the primary display without a console or service window.

#### Scenario: Open from the desktop
- **WHEN** the user double-clicks the shortcut with no running instance
- **THEN** one panel opens in «ожидание» and capture stays off until «Старт»

#### Scenario: Return to the running panel
- **WHEN** the shortcut is invoked again while the panel is open or minimized
- **THEN** the existing panel returns to the foreground without starting another session or changing capture state

#### Scenario: Close an active panel
- **WHEN** the user closes the panel while listening
- **THEN** capture and recognition stop, late results are discarded and the application exits

### Requirement: Floating panel over other windows
The system SHALL show one compact floating panel that the user can move, resize, and pin above other windows, including a conference window.

#### Scenario: Pin panel above a conference
- **WHEN** the user starts the application and pins the panel
- **THEN** the panel stays visible above other windows and can be moved and resized by the user

### Requirement: Panel content during a session
The panel SHALL display the recognized question, the answer appearing gradually as subtitles, a status indicator, and a Start/Stop control.

#### Scenario: Show question and streaming answer
- **WHEN** a complete question has been recognized and an answer is arriving
- **THEN** the panel shows the question text, the answer growing as new words arrive, and the current status

### Requirement: In-memory history of completed hints
The panel SHALL show completed question and answer pairs in arrival order in a scrollable history without automatic expiry.

#### Scenario: Keep adjacent hints distinct while streaming
- **WHEN** another answer streams after a completed pair
- **THEN** the panel separates pairs with a visible rule, labels and spaces the question and answer blocks, and preserves boundaries on every update

#### Scenario: Identify the model that answered
- **WHEN** a completed response includes the actual model name
- **THEN** the panel shows it next to that answer without another request and leaves the label unqualified when the name is absent

#### Scenario: Stop during generation and resume
- **WHEN** the user stops listening while an answer is pending and later starts listening again
- **THEN** capture and pending generation stop, earlier completed pairs stay available and neither partial nor late results enter history

#### Scenario: Clear history explicitly
- **WHEN** the user selects Clear history
- **THEN** the panel and in-memory list discard completed pairs and the follow-up context without changing the listening state

#### Scenario: Reopen after exit
- **WHEN** the user opens a new application process
- **THEN** the history is empty

### Requirement: Visible session statuses
The panel SHALL show a colored indicator and short caption next to status. The lamp SHALL follow the actual session and capture state, not a timer or the button press alone. Stop SHALL keep history.

#### Scenario: Idle and stopped indicator is red
- **WHEN** the panel is idle or the user presses Stop
- **THEN** the indicator is red with a stopped caption, and completed history remains

#### Scenario: Listening and ordinary speech stay yellow
- **WHEN** Start succeeded, capture is actually running, and no complete question is being answered
- **THEN** the indicator is yellow, including while ordinary conversation is recognized as speech

#### Scenario: Recognized question turns the indicator green
- **WHEN** a complete question is recognized and a hint is forming or displayed
- **THEN** the indicator is green until the answer finishes, then yellow if capture is still running

#### Scenario: Failure shows a red indicator and reason
- **WHEN** capture, recognition, or answering fails
- **THEN** the indicator is red and the caption states the clear reason

### Requirement: Separate settings
Settings SHALL open from a Settings button next to Start and Stop in a separate window. That window SHALL include GigaChat and Groq API key fields, selection of already connected models within the current architecture, and an explicit connection check. Audio source, font size, and appearance remain later full-settings fields.

#### Scenario: Settings stay off the compact working surface
- **WHEN** the user opens Settings
- **THEN** a separate window shows masked key fields, connected-model choices, and Check connection, while the compact panel remains the call surface

### Requirement: No audio playback and no conference control
The panel SHALL NOT speak answers aloud and SHALL NOT inject audio, video, or control commands into the conference.

#### Scenario: Answer stays silent
- **WHEN** an answer is displayed on the panel
- **THEN** the application does not play the answer as speech and does not send media or commands to the conference application

### Requirement: Screen-share visibility is verified, not assumed
During a normal video call the panel SHALL be intended for the local user only. For screen demonstration the user SHALL share the conference application window. The product SHALL additionally check whether the panel can be excluded from screen capture. Documentation and UI SHALL NOT claim that the panel is invisible to every recording or sharing method until that claim is confirmed by tests.

#### Scenario: Ordinary video call without sharing the desktop
- **WHEN** the user is in a normal video call and does not share the screen
- **THEN** remote participants see the conference video, not the local floating panel

#### Scenario: Unverified capture exclusion is not promised
- **WHEN** exclusion of the panel from screen capture has not been tested on the current Windows setup
- **THEN** the product does not state that the panel is hidden from screen sharing or recording

### Requirement: Provider status and session usage
The panel SHALL show timestamped provider snapshots, active or last answer model, fallback reason and session token counts without changing routing, starting capture or issuing inference probes.

#### Scenario: No confirmed balance
- **WHEN** Ultra package lookup fails or a Groq provider omits a remaining quota
- **THEN** the panel stays responsive, shows a concrete Ultra reason or an unknown Groq value, and does not estimate a balance

#### Scenario: Ultra remainder comes from the matching token package
- **WHEN** GET /balance returns HTTP 200 with a single GigaChat-Ultra package
- **THEN** the panel shows that package remainder for the GigaChat-3-Ultra primary model

#### Scenario: Ultra balance updates without a button
- **WHEN** the panel opens or a later automatic check is due
- **THEN** Ultra balance is refreshed in the background without a dedicated balance button and without blocking the panel

#### Scenario: Independent Groq quotas
- **WHEN** transcription and backup generation return rate headers
- **THEN** Whisper requests remain separate from GPT-OSS requests and tokens, with warnings for low remaining quotas

#### Scenario: Cloudflare fallback readiness and Neuron limit stay separate
- **WHEN** the panel shows provider status
- **THEN** Cloudflare Whisper readiness and remaining free Neurons are shown separately from Groq Whisper requests, and three-question live readiness stays unconfirmed after the incomplete 1/3 live check

#### Scenario: Fallback and restart
- **WHEN** a fallback completes and the user stops the session
- **THEN** the panel retains the reported model, safe switch reason and confirmed usage until the next successful start
