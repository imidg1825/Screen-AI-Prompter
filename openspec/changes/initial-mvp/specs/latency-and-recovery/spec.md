# Spec Delta

## Purpose

Задаёт измеряемую задержку полного короткого ответа, понятные ошибки сети и сервисов, а также приёмочные проверки скорости и повторного запуска.

## ADDED Requirements

### Requirement: Latency target is a measured goal, not a promise
The target SHALL be a full short answer 3 to 4 seconds after the question actually ends, with 5 seconds as the maximum in normal mode and 7 seconds as the maximum when fallback is used. Meeting the target SHALL be confirmed by measurement. The product SHALL NOT claim the target is met before those measurements exist.

#### Scenario: Measure to the full short answer
- **WHEN** a complete question ends and the model returns a short answer
- **THEN** the recorded latency is the interval from the actual question end to the complete short answer on the panel, and the first meaningful text time is recorded separately

#### Scenario: Each question keeps its own STT and answer times
- **WHEN** a completed question is recognized and answered
- **THEN** the session records that question identifier, STT time, model answer time, and total time from speech end

#### Scenario: Unmeasured speed is not advertised as achieved
- **WHEN** acceptance measurements of full-answer latency have not been completed
- **THEN** documentation and UI do not state that the 3–4 second, 5-second, or 7-second figures are already achieved

### Requirement: Quality takes priority over speed
Quality SHALL take priority over speed. The product SHALL NOT drop question conditions, answer options, or answer completeness in order to meet the latency target.

#### Scenario: Speed check does not drop question conditions
- **WHEN** a complete question includes conditions or answer options
- **THEN** those conditions and options are kept for answering even if the latency measurement is longer

### Requirement: Normal conditions are defined for the speed check
The 5-second normal maximum and the 7-second fallback maximum SHALL apply under normal conditions: the selected audio source is available, recognition and generation connections are working, the network is usable, and the question is a complete Russian utterance without a service error. Conditions outside this set SHALL be recorded separately and SHALL NOT be used to claim the guideline.

#### Scenario: Speed check uses working connections
- **WHEN** a latency acceptance run is performed
- **THEN** the run records that capture, recognition, generation, and network were working, or else the run is marked as not representing normal conditions

### Requirement: Understandable errors for network, recognition, and limits
A network error, recognition failure, or exhausted limit SHALL be shown to the user as a clear message. The session SHALL remain under user control, including Stop. Exhaustion of a free speech-recognition quota SHALL NOT trigger an automatic paid transition.

#### Scenario: Network loss is shown
- **WHEN** the network fails during recognition or answer generation
- **THEN** the panel shows a clear error and does not present a fabricated answer

#### Scenario: Limit exhaustion is shown
- **WHEN** the recognition or generation service reports that a limit is exhausted
- **THEN** the panel shows a clear limit message

#### Scenario: Free speech quota exhaustion stays unpaid
- **WHEN** the free speech-recognition quota is exhausted
- **THEN** the panel shows a clear quota message and the product does not switch to a paid recognition plan

### Requirement: Stop and restart
Stop SHALL forcibly end capture and recognition. After Stop, the user SHALL be able to start a new session.

#### Scenario: Stop then start again
- **WHEN** the user presses Stop during an active session and later presses Start
- **THEN** capture and recognition stop completely, and a new session can be started

### Requirement: Stage-one acceptance uses tests and measurements
Stage one SHALL be accepted only when the helper stably captures audio, recognizes a Russian question, obtains an answer through the selected model, shows it in the movable panel, and passes speed checks. Checks SHALL use test questions, agreed training calls, and measurements rather than subjective impression.

#### Scenario: Acceptance run covers the required cases
- **WHEN** stage-one acceptance is executed
- **THEN** the recorded results include capture, Russian question recognition, model answer, panel display, measured full-answer latency, first-text latency, pauses, consecutive questions, network loss, stop, restart, and the verified speech-recognition candidate

#### Scenario: Measurements survive panel updates
- **WHEN** five different questions are played once each through the system output in a single ordinary session
- **THEN** the tester checks each visible answer and correlates the end of speech, recognition, first useful text and complete display by session and question ID without logging audio, text or credentials

### Requirement: Training mode tunes the pipeline
Training or test mode SHALL be used to configure and measure the system. It SHALL NOT require mandatory fine-tuning of a language model.

#### Scenario: Training mode does not require model fine-tuning
- **WHEN** the user runs training or test mode
- **THEN** the product uses that mode to tune and measure the pipeline, without requiring local model training
