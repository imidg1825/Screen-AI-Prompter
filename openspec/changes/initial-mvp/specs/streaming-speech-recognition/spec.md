# Spec Delta

## Purpose

Преобразует звук созвона в русский текст через сменный адаптер распознавания. В личном режиме MVP распознавание должно оставаться без расходов и без локальной нейросети, а поддержка кандидатов подтверждается только проверкой.

## ADDED Requirements

### Requirement: Speech recognition stays separate from answer generation
Speech recognition SHALL run through a separate recognition path. The generation connection, including Sign in with ChatGPT, SHALL NOT be treated as the speech-recognition path.

#### Scenario: Recognition is not done through ChatGPT plan generation
- **WHEN** the user is signed in with ChatGPT for answer generation
- **THEN** counterpart audio is still sent to the separate speech-recognition path, not to the ChatGPT text-generation channel

### Requirement: Replaceable speech-recognition adapter
The application SHALL use a replaceable speech-recognition adapter. The listening, question, and panel flow SHALL NOT depend on one recognition vendor.

#### Scenario: Adapter can be swapped without changing the session flow
- **WHEN** the active recognition adapter is replaced with another agreed adapter
- **THEN** Start, Stop, question handling, and answer display continue to use the same session flow

### Requirement: Personal MVP recognition has zero speech-recognition cost
In personal MVP mode, speech recognition SHALL require no purchase of credits, no bank-card binding, and no local neural network. The product SHALL NOT download or install a local speech model for this mode.

#### Scenario: Personal mode does not demand paid speech setup
- **WHEN** the user prepares personal MVP mode for speech recognition
- **THEN** the product does not require buying credits, binding a bank card, or installing a local speech model

### Requirement: First candidate is Chrome Web Speech API and is not pre-approved
The first candidate to verify SHALL be the built-in Chrome Web Speech API using cloud Russian recognition and streaming intermediate results. Documentation and UI SHALL NOT treat this candidate as supported until verification is complete.

#### Scenario: Unverified Web Speech candidate is not marked supported
- **WHEN** Chrome Web Speech API has not completed the agreed recognition checks
- **THEN** the product and project documents do not claim that this candidate already works for the MVP

### Requirement: Web Speech verification covers system audio and session fitness
Verification of the Web Speech candidate SHALL check whether captured system audio can be supplied to recognition, long-session stability, Russian accuracy, privacy behavior, and the time from the end of a complete question to the first useful hint. A failed or incomplete check SHALL keep the candidate unverified.

#### Scenario: System-audio handoff is tested explicitly
- **WHEN** Web Speech verification is performed
- **THEN** the recorded result states whether captured system audio was accepted, and a microphone-only success is not treated as proof of system-audio support

#### Scenario: Long session and privacy are part of the same check
- **WHEN** Web Speech verification is performed
- **THEN** the recorded result includes long-session stability, Russian accuracy, where audio is processed, and measured time from complete-question end to the first useful hint

### Requirement: Fallback candidate is Groq Whisper Large V3 Turbo on the free tier
If the first candidate fails verification, the fallback candidate SHALL be Groq Whisper Large V3 Turbo used only within the free tier. This path SHALL be treated as fragment transcription, not as a full audio stream, and SHALL observe current API limits such as request rate, audio duration, and upload size.

#### Scenario: Fallback is not described as full streaming
- **WHEN** the Groq fallback is documented or selected after Web Speech verification fails
- **THEN** the product describes it as fragment processing and does not claim equivalent continuous streaming

#### Scenario: Current API limits are recorded during fallback verification
- **WHEN** Groq fallback verification is performed
- **THEN** the check records the free-tier limits in force at that time and whether fragment transcription met accuracy, privacy, and latency needs

### Requirement: Free-quota exhaustion stops without a paid upgrade
If a free recognition quota is exhausted, the system SHALL show a clear message and SHALL NOT automatically switch to a paid plan, buy credits, or bind a payment method.

#### Scenario: Exhausted free quota shows a message
- **WHEN** the active free recognition quota is exhausted during or before a session
- **THEN** the user sees a clear quota message, recognition does not continue on a paid path, and no automatic upgrade occurs

### Requirement: Cloudflare Whisper is an independent STT fallback pending live check
The product SHALL keep Groq Whisper as the primary fragment STT and Cloudflare Workers AI `@cf/openai/whisper-large-v3-turbo` as a Workers Free fallback. Failover SHALL be sequential, once per fragment, with a bounded wait and no paid upgrade.

#### Scenario: Fallback stays unused while Groq succeeds
- **WHEN** Groq returns a usable transcript for the current fragment
- **THEN** Cloudflare is not called and the question is emitted once

#### Scenario: Fallback runs once only after Groq unavailability or limit
- **WHEN** Groq is unavailable or its free quota is exhausted for the current fragment
- **THEN** Cloudflare transcribes that same fragment once, the question is not duplicated or lost, and no paid Workers plan or credit purchase occurs

#### Scenario: Known Groq quota or error switches immediately
- **WHEN** Groq reports an exhausted free quota or an explicit recognition error
- **THEN** Cloudflare is called immediately for that fragment without waiting for a hang timeout

#### Scenario: Hung Groq wait is bounded
- **WHEN** Groq does not answer within the live-call STT deadline
- **THEN** the same fragment is sent once to Cloudflare, the question is kept once, and the product does not wait 60 seconds

#### Scenario: Exhausted provider is not retried on later fragments
- **WHEN** Groq or Cloudflare free quota is already known to be exhausted
- **THEN** later fragments do not call that exhausted provider again

#### Scenario: Temporary Groq failure returns to primary later
- **WHEN** Groq timed out or had a temporary error on one fragment and a later fragment starts
- **THEN** the later fragment tries Groq again before Cloudflare

#### Scenario: Stop drops a late STT result
- **WHEN** the user presses Stop while STT is still waiting
- **THEN** a late transcript is ignored and no answer is generated from it

#### Scenario: Exhausted Cloudflare free quota shows a clear error
- **WHEN** Cloudflare fallback is needed and its free Neuron allocation is exhausted
- **THEN** the panel shows a clear quota error and recognition does not continue on Workers Paid

### Requirement: Three-question live fallback readiness stays unconfirmed
Five WAV checks, one silent pipeline run, and one live WASAPI question SHALL confirm fallback routing only. Three-question live readiness SHALL remain unconfirmed after a retry that produced three Cloudflare HTTP 200 responses after one local Groq 429, but only one of three fragments became a finished question-answer pair.

#### Scenario: Incomplete three-question live retry does not confirm readiness
- **WHEN** a three-question live retry returns three Cloudflare HTTP 200 responses after one local Groq 429, but only one fragment becomes a finished pair
- **THEN** three-question live readiness remains unconfirmed

### Requirement: Incremental Russian text when the active path can provide it
When the active recognition path can return partial results, it SHALL produce Russian text incrementally as speech arrives. A fragment fallback SHALL still return Russian text for each processed fragment and SHALL NOT be required to emit the same live partial stream.

#### Scenario: Partial text appears on a streaming candidate
- **WHEN** the Web Speech candidate is active and a counterpart speaks a Russian question after Start
- **THEN** recognized text becomes available in parts before the full call ends

#### Scenario: Fragment fallback returns text per fragment
- **WHEN** the Groq fallback is active and a speech fragment is submitted
- **THEN** the adapter returns Russian text for that fragment without claiming continuous interim results

#### Scenario: Finished fragment is transcribed once from memory
- **WHEN** the experimental Whisper path hears speech and then the agreed silence close
- **THEN** the finished fragment is transcribed once from memory, silence-only audio is not sent, the same fragment is not transcribed again, and audio is not written to disk by default

#### Scenario: Playback stops producing packets after speech
- **WHEN** a valid speech fragment is open, capture remains healthy and no more PCM arrives for the configured closing pause
- **THEN** the recognizer closes the fragment once using elapsed time since the last voiced packet and does not submit idle time or short noise alone

#### Scenario: Ordinary prototype can use Whisper while keeping Web Speech rollback
- **WHEN** the ordinary prototype is prepared after the synthetic comparison
- **THEN** it may use Groq Whisper fragments experimentally, Chrome Web Speech remains available for rollback, and recognition context stays neutral without a Python-only dictionary

### Requirement: Recognition failure is shown and does not invent a question
If recognition fails, times out, or returns unusable text, the system SHALL show a clear error or an unreadable-question state and SHALL NOT invent a question for the model.

#### Scenario: Failed recognition does not trigger a fabricated question
- **WHEN** the recognition path returns an error or no usable text
- **THEN** the panel shows a clear failure or that the question was not recognized, and no generated answer is presented as if a question had been heard
