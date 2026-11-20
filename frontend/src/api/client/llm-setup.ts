import { create } from 'zustand'

const setupIssues = ['LLM_NOT_CONFIGURED', 'LLM_INVALID_KEY', 'LLM_INSUFFICIENT_BALANCE'] as const
export type LlmSetupIssue = (typeof setupIssues)[number]

export const useLlmSetupStore = create<{ issue: LlmSetupIssue | null }>(() => ({ issue: null }))

export function reportLlmSetupIssue(code: string | undefined): void {
  const issue = setupIssues.find((entry) => entry === code)
  if (issue) useLlmSetupStore.setState({ issue })
}

export function dismissLlmSetupIssue(): void {
  useLlmSetupStore.setState({ issue: null })
}
