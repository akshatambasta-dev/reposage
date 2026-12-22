/**
 * Typed frontend client for submitting voice commands to the backend API.
 */

export interface VoiceRequestPayload {
  command: string;
  confirmed?: boolean;
}

export interface VoiceResponse {
  status: "ok" | "confirmation_required" | "unauthorized";
  provider?: string;
  model?: string;
  fallback_used?: boolean;
  fallback_reason?: string;
  reply?: string;
  error?: string;
}

export async function sendVoiceCommand(
  payload: VoiceRequestPayload,
  apiToken: string,
  baseUrl = "",
): Promise<VoiceResponse> {
  const response = await fetch(`${baseUrl}/api/voice-command`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiToken}`,
    },
    body: JSON.stringify({
      command: payload.command,
      confirmed: payload.confirmed ?? false,
    }),
  });

  if (!response.ok) {
    throw new Error(`Voice command request failed with status ${response.status}`);
  }
  return (await response.json()) as VoiceResponse;
}

export const checkAssistantHealth = async (baseUrl = ""): Promise<{ status: string }> => {
  const response = await fetch(`${baseUrl}/api/health`);
  return (await response.json()) as { status: string };
};
