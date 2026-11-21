import type { KeyboardEvent } from 'react'

/** 中文输入法确认候选字时也可能报告 Enter；保持原来的输入行为。 */
export function submitOnEnter(event: KeyboardEvent<HTMLTextAreaElement>, submit: () => void): void {
  if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (!event.repeat) submit()
}
