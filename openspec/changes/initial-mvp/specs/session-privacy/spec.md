# Spec Delta

## Purpose

Ограничивает прослушивание явным действием пользователя, требует согласия там, где оно нужно, и защищает ключи, токены и материалы созвона.

## ADDED Requirements

### Requirement: Listening starts only by user action
The product SHALL enable listening only when the user starts it. It SHALL NOT capture conference audio while idle.

#### Scenario: Idle product does not listen
- **WHEN** the application is open and the user has not started a session
- **THEN** conference audio is not captured

### Requirement: Consent for workplace call processing
For work conferences the user SHALL obtain consent to audio processing where that consent is required. Conversation recording SHALL occur only with the consent required from participants.

#### Scenario: Recording is not started without the required consent
- **WHEN** Conversation recording is requested and the required participant consent has not been given
- **THEN** recording does not start

### Requirement: Secrets are stored securely
Tokens and keys SHALL be stored in protected local storage. They SHALL NOT be placed in source control, project files, or GitHub.

#### Scenario: Credentials are absent from the repository
- **WHEN** the project is inspected for publication
- **THEN** ChatGPT tokens, API keys, and similar secrets are not present in repository files

#### Scenario: Settings keys stay masked and out of reports
- **WHEN** the user enters or later views GigaChat or Groq keys in Settings
- **THEN** the fields stay masked, stored secrets remain outside the repository, existing local keys still load, and raw keys do not appear in logs or reports

#### Scenario: Cloudflare Account ID and token stay out of the repository
- **WHEN** Cloudflare fallback credentials are saved or viewed in Settings
- **THEN** the token is masked, both values stay in protected local storage outside the repository, and they do not appear in logs or reports

### Requirement: Call materials and personal data are not published
Personal data, secrets, transcripts, and call audio SHALL NOT be published to GitHub.

#### Scenario: Session artifacts stay off GitHub
- **WHEN** a session produces a transcript or recording under an explicit recording mode
- **THEN** those artifacts remain in the user-selected local folder and are not added to the published repository

### Requirement: Cloud recognition privacy is verified, not assumed
Cloud speech recognition sends call audio off the device. The product SHALL disclose that recognition audio is processed by the active cloud recognizer. Privacy fitness of a recognition candidate SHALL be confirmed by verification and SHALL NOT be assumed from the candidate name alone.

#### Scenario: User is told that recognition audio leaves the device
- **WHEN** a cloud speech-recognition candidate is used in a session
- **THEN** the product discloses that recognition audio is processed by that cloud recognizer

#### Scenario: Unverified privacy is not claimed
- **WHEN** privacy behavior of the active recognition candidate has not been checked
- **THEN** documentation does not claim that the candidate already meets the MVP privacy bar
