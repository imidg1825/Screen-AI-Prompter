# Spec Delta

## Purpose

Определяет момент, когда вопрос собеседника произнесён целиком, чтобы ответ не начинался по незавершённой фразе и учитывал естественные паузы.

## ADDED Requirements

### Requirement: Wait for a complete question
The system SHALL first hear the question in full, including all stated conditions and answer options, and SHALL send text to the selected model only after the question is judged complete. It SHALL NOT send interim speech. It SHALL NOT start answering an unfinished phrase.

#### Scenario: Incomplete phrase does not start an answer
- **WHEN** the counterpart has begun a question and has not yet finished it
- **THEN** the model is not asked to answer, and the panel does not present a generated answer for that unfinished phrase

#### Scenario: Choice question keeps all spoken options
- **WHEN** the counterpart asks a choice question and then speaks the answer options
- **THEN** the text sent for answering includes the question and the spoken options, and the model is not asked before those options are heard

#### Scenario: Interim speech is not sent
- **WHEN** recognition has only intermediate or unfinished speech
- **THEN** that interim text is not sent to the model

### Requirement: Natural pauses do not end the question
The completion decision SHALL take natural pauses inside a spoken question into account, so a short hesitation does not by itself close the question.

#### Scenario: Mid-question pause keeps listening
- **WHEN** the counterpart pauses briefly in the middle of a question and then continues the same question
- **THEN** the system keeps the utterance open and does not treat the pause as the end of the question

### Requirement: Repeats are removed before generation
Before sending the question to the model, the system SHALL remove obvious repeated fragments from the recognized text while preserving the complete question meaning.

#### Scenario: Repeated words are not sent as a longer question
- **WHEN** recognition contains an obvious repeat of the same fragment inside one completed question
- **THEN** the text sent for answering contains the question once, without the duplicate fragment

### Requirement: Completed question is forwarded once
After the question is complete, the cleaned full question SHALL be passed to the selected model. While the user has not pressed Stop, the system SHALL continue listening for later questions.

#### Scenario: Full question is sent after completion
- **WHEN** the counterpart finishes a complete question
- **THEN** the cleaned full question is sent to the selected model

#### Scenario: Next question is accepted without restarting
- **WHEN** one answer has been shown and the counterpart asks another question while the session is still running
- **THEN** the system listens for and processes the next complete question without requiring the user to press Start again
