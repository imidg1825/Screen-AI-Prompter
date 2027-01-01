# Spec Delta

## Purpose

Формирует готовую устную подсказку на языке собеседника и показывает её потоком, чтобы первые полезные слова появлялись сразу, без ожидания конца генерации.

## ADDED Requirements

### Requirement: Spoken hint in the counterpart language
The selected model SHALL produce a ready spoken reply in the counterpart language, not a reference note. Quality of the hint SHALL take priority over speed. The product SHALL NOT shorten meaning mechanically or mix two model texts.

#### Scenario: Shared concise spoken hint
- **WHEN** the primary or fallback provider answers an ordinary question
- **THEN** both use the same domain-neutral system instruction for a spoken reply of one or at most two short sentences in simple words, with an everyday example when it helps, without unnecessary terminology, direct address, bureaucratic wording, long code samples, unnecessary parentheses, preamble or restating the question, preserving essential terms, conditions and exceptions without client-side truncation

#### Scenario: Answer follows the counterpart language
- **WHEN** a complete question is sent to a working model connection
- **THEN** the panel shows a short spoken hint in the counterpart language

#### Scenario: Explicit request for more detail uses last session context
- **WHEN** the counterpart explicitly asks to explain in more detail
- **THEN** the product sends only the last question and last answer of the current session as extra context, returns a fuller spoken reply, writes nothing to disk, and forgets that context when history is cleared

### Requirement: One whole answer without mixing or duplication
The panel SHALL show one whole answer for a question. Ultra and fallback text SHALL NOT be mixed, duplicated, or shown as two competing answers.

#### Scenario: Fallback replaces a missing Ultra answer
- **WHEN** Ultra does not produce a meaningful answer and the fallback succeeds
- **THEN** the panel shows one whole Groq answer and does not also show Ultra fragments

### Requirement: Stream the first words immediately
The first words of the answer SHALL appear on the panel as they are received. The UI SHALL NOT wait for the full answer before showing the first content.

#### Scenario: First tokens appear before completion
- **WHEN** the model starts returning the answer
- **THEN** the first received words become visible on the panel before the full answer has finished generating

### Requirement: Do not invent an answer without a recognized question or enough data
If the question was not recognized or the available data are insufficient, the system SHALL NOT invent an answer. It SHALL be able to suggest a clarification instead.

#### Scenario: Unrecognized question does not produce a made-up hint
- **WHEN** the question text is missing or unusable
- **THEN** the panel does not show a fabricated answer and can ask the user to clarify or wait for a clearer question

#### Scenario: Insufficient data yields a clarification, not a guess presented as fact
- **WHEN** the recognized question cannot be answered usefully from available information
- **THEN** the panel shows a clarification request or an explicit statement that the answer cannot be given, rather than an invented fact

### Requirement: A new question updates the current hint without erasing history
When a new complete question is processed, the panel SHALL update the current hint to that new question and its answer.

#### Scenario: Second question updates the panel
- **WHEN** a new complete question is accepted after a previous hint
- **THEN** the panel shows the new question and streams the new answer as the current hint
