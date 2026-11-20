import { API_ERROR_CODES, ApiError, apiRequest, reportLlmSetupIssue } from '@/api/client'

/** Before starting a model-backed action, read only the public endpoint configuration. */
export async function requireLlmApi(page: 'play' | 'prepare' | 'npc', signal?: AbortSignal): Promise<void> {
  const { llm } = await apiRequest('get', '/api/system/config', { signal })
  const endpoint = llm.mode === 'global' ? llm.global : llm.pages[page]
  if (endpoint?.hasApiKey) return

  const code = 'LLM_NOT_CONFIGURED'
  reportLlmSetupIssue(code)
  throw new ApiError({ code, message: API_ERROR_CODES[code] })
}
