/**
 * #170 G4b: the messages of an Antigravity conversation (G4 brief, "G4b").
 *
 *   - The notice kinds "system-message" and "checkpoint" (the SYSTEM_MESSAGE
 *     and CHECKPOINT steps) have the labels "System message" and
 *     "Checkpoint": in the viewer's folded notice row, and in the sender
 *     label that the copy and the exports use (`senderLabel`).
 *   - Every reply names its model with the assistant label:
 *     "Antigravity gemini-4-neon-high".
 *
 * Each `it.fails` (comment "170 G4b coder") fails today for the reason in its
 * comment; the coder turns it into `it`.
 */
import { createElement, type ComponentType, type ReactNode } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { mockMessages } from '../mocks/data'
import { serveApp } from '../sources/fakeRegistry'
import type { Message } from '@/lib/types'
import { ANTIGRAVITY, MODEL, clearLocalStorage, importModule, setAntigravityRegistry } from './antigravityHelpers'

const assistant = mockMessages.find((m) => m.sender === 'assistant')!

/** A message with a notice kind that the type may not know yet. */
function notice(kind: string, text: string): Message {
  return { ...assistant, uuid: `notice-${kind}`, text, content: [{ type: 'text', text }], notice_kind: kind } as unknown as Message
}

function reply(model: string | null): Message {
  return { ...assistant, uuid: 'reply-1', model }
}

async function renderBubble(message: Message) {
  const { AppProviders } = await importModule<{ AppProviders: ComponentType<{ children: ReactNode }> }>(
    '@/test/sources/harness',
  )
  const { MessageBubble } = await importModule<{ MessageBubble: ComponentType<Record<string, unknown>> }>(
    '@/components/message/MessageBubble',
  )
  serveApp({})
  render(
    createElement(
      AppProviders,
      null,
      createElement(MessageBubble, { message, conversationId: 'c-1', conversationSource: ANTIGRAVITY.id }),
    ),
  )
}

type ModelNameModule = {
  NOTICE_LABELS: Record<string, string>
  senderLabel: (message: Message, assistantLabel: string) => string
}

const loadModelName = () => importModule<ModelNameModule>('@/lib/modelName')

const KINDS = [
  ['system-message', 'System message', 'The garden plan was loaded.'],
  ['checkpoint', 'Checkpoint', 'Checkpoint: the bed plan is saved.'],
] as const

beforeEach(() => {
  clearLocalStorage()
  setAntigravityRegistry()
})

describe('Antigravity notice labels', () => {
  for (const [kind, label, text] of KINDS) {
    // 170 G4b coder: NOTICE_LABELS has no entry for the new kind today.
    it(`NOTICE_LABELS["${kind}"] is "${label}"`, async () => {
      const { NOTICE_LABELS } = await loadModelName()
      expect(NOTICE_LABELS[kind]).toBe(label)
    })

    // 170 G4b coder: today the sender label falls back to the raw kind string.
    it(`senderLabel of a "${kind}" notice (copy, exports) is "${label}"`, async () => {
      const { senderLabel } = await loadModelName()
      expect(senderLabel(notice(kind, text), ANTIGRAVITY.assistant_label)).toBe(label)
    })

    // 170 G4b coder: today the folded row's button has no text for the new kind.
    it(`the viewer shows a "${kind}" notice as a folded "${label}" row with its text inside`, async () => {
      await renderBubble(notice(kind, text))
      const row = await screen.findByTestId('notice-row')
      expect(row).toHaveAttribute('data-kind', kind)
      const toggle = screen.getByRole('button', { name: label })
      expect(toggle).toHaveAttribute('aria-expanded', 'false')
      expect(screen.queryByText(text)).toBeNull()
      await act(async () => {
        fireEvent.click(toggle)
      })
      expect(screen.getByText(text)).toBeInTheDocument()
    })
  }

  it('the old kind "system-reminder" keeps its label (Claude Code)', async () => {
    const { NOTICE_LABELS } = await loadModelName()
    expect(NOTICE_LABELS['system-reminder']).toBe('System reminder')
  })
})

describe('Antigravity reply label', () => {
  it(`a reply with a model says "Antigravity ${MODEL}" in the viewer`, async () => {
    await renderBubble(reply(MODEL))
    expect(await screen.findByText(`Antigravity ${MODEL}`)).toBeInTheDocument()
    expect(screen.queryByText(/^Claude/)).toBeNull()
  })

  it('a reply with no model says "Antigravity"', async () => {
    await renderBubble(reply(null))
    expect(await screen.findByText('Antigravity')).toBeInTheDocument()
  })

  it(`senderLabel (copy, exports) of a reply is "Antigravity ${MODEL}"`, async () => {
    const { senderLabel } = await loadModelName()
    expect(senderLabel(reply(MODEL), ANTIGRAVITY.assistant_label)).toBe(`Antigravity ${MODEL}`)
  })
})
