# Spec Delta

## Purpose

Подключает генерацию ответа через основную модель GigaChat Ultra, независимый резерв Groq GPT-OSS 120B, отдельный способ ChatGPT Plus и собственный API-ключ пользователя.

## ADDED Requirements

### Requirement: GigaChat Ultra is the primary generation model
The current stage SHALL use GigaChat Ultra as the primary model for streamed Russian answers. The product SHALL request GigaChat Ultra through its official API.

#### Scenario: Working Ultra answers without the fallback
- **WHEN** a complete question is sent and GigaChat Ultra returns a meaningful answer
- **THEN** the panel shows that Ultra answer, and Groq GPT-OSS 120B is not called for the same question

### Requirement: Groq GPT-OSS 120B is the independent fallback
Groq GPT-OSS 120B SHALL be the independent fallback model. On an explicit Ultra error or exhausted Ultra quota the product SHALL switch immediately. If no meaningful Ultra answer arrives, the product SHALL switch 5 seconds after the request was sent. The user SHALL receive one whole answer, without mixing or duplicating Ultra and Groq text.

#### Scenario: Explicit Ultra failure switches immediately
- **WHEN** Ultra returns an explicit error or a quota-exhausted response
- **THEN** the product cancels the remaining Ultra attempt if it is still active and requests one whole answer from Groq GPT-OSS 120B

#### Scenario: Missing meaningful Ultra text switches after 5 seconds
- **WHEN** Ultra has not produced meaningful answer text within 5 seconds after the request was sent
- **THEN** the product switches to Groq GPT-OSS 120B, ignores late Ultra fragments, and shows one whole Groq answer

#### Scenario: Started Ultra text is not glued to fallback text
- **WHEN** Ultra has already started displaying answer text and a fallback switch later occurs
- **THEN** the product does not append Groq text to the already shown Ultra text

### Requirement: Official ChatGPT sign-in remains a separate unfinished connection
ChatGPT Plus SHALL remain a separate connection method through the official Sign in with ChatGPT flow, without a separate API key for generation. Availability SHALL be confirmed by a real sign-in and a test generation request. The current real authorization SHALL be treated as incomplete because it ended with HTTP 403 unsupported_country_region_territory.

#### Scenario: Successful personal connection
- **WHEN** the user completes official ChatGPT sign-in, grants plan usage, and a test generation request succeeds
- **THEN** the product treats ChatGPT Plus mode as connected and can request streamed answers without a user-supplied generation API key

#### Scenario: Sign-in without a successful test is not treated as ready
- **WHEN** ChatGPT sign-in finishes but the test generation request fails, plan usage is not granted, or the provider returns HTTP 403 unsupported_country_region_territory
- **THEN** ChatGPT Plus mode is not marked ready, and the user sees a clear reason

### Requirement: ChatGPT plan usage does not cover speech recognition
According to the official Sign in with ChatGPT limitations, this flow supports text generation and does not support audio input or the transcription API. The product SHALL keep speech recognition on the separate replaceable recognition adapter even when ChatGPT Plus mode is active.

#### Scenario: ChatGPT Plus still needs separate recognition
- **WHEN** ChatGPT Plus mode is connected
- **THEN** speech recognition continues through the separate recognition adapter

### Requirement: OpenRouter is not part of the first MVP stage
OpenRouter SHALL remain outside the first MVP stage and SHALL belong to MVP stage 2.

#### Scenario: First stage does not require OpenRouter
- **WHEN** the first MVP stage is prepared
- **THEN** answer generation does not depend on OpenRouter

### Requirement: BYOK public mode with interchangeable providers
Public mode SHALL let the user connect a model with their own API key. Providers SHALL be interchangeable. The application core SHALL NOT depend on one specific generation model.

#### Scenario: Switch generation provider in BYOK mode
- **WHEN** the user selects another supported provider and supplies that provider's credentials
- **THEN** answer generation uses the selected provider without requiring a change to the listening and panel flow

### Requirement: Connection check for a user API key
Settings SHALL include a Check connection action that runs only on an explicit user click. The check SHALL NOT start paid generation automatically. It SHALL report either that the connection works or a clear cause: invalid key, no access to the model, limit, or network. Default models and the current provider list SHALL stay unchanged.

#### Scenario: Invalid key is reported clearly
- **WHEN** the user runs Check connection with an invalid API key
- **THEN** the result states that the key is invalid, and the key value is not shown in the result or logs

#### Scenario: Working key reports success
- **WHEN** the user runs Check connection with a valid key that can reach the selected model
- **THEN** the result states that the connection works

#### Scenario: Opening settings does not probe providers
- **WHEN** the user opens Settings or saves keys without pressing Check connection
- **THEN** no provider generation or automatic paid request is sent

### Requirement: User API key is masked and not leaked
A user API key SHALL be masked in the interface, SHALL NOT be written to logs, and SHALL NOT be sent to unrelated services.

#### Scenario: Key stays masked
- **WHEN** the user enters or later views the API key field
- **THEN** the key is masked, and the raw key does not appear in logs

### Requirement: No local large language models in MVP
The MVP SHALL NOT download or install local large language models. Personal MVP speech recognition SHALL likewise avoid a local speech neural network.

#### Scenario: Setup does not fetch a local model
- **WHEN** the user installs or starts the MVP
- **THEN** the product does not download a local language model as part of setup or first run

#### Scenario: Personal recognition does not install a local speech model
- **WHEN** the user starts personal MVP recognition
- **THEN** the product does not download or install a local speech model for that path
