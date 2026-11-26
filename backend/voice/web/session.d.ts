export type CallPhase = 'permission' | 'connecting' | 'connected' | 'ended';
export type VoiceEvent =
  | { type: 'state'; phase: CallPhase; text: string }
  | { type: 'transcript'; role: 'caller' | 'assistant'; text: string }
  | { type: 'partial'; text: string }
  | { type: 'notice'; text: string }
  | { type: 'lookup'; options: unknown[] }
  | { type: 'receipt'; status: 'booked' | 'cancelled'; appointment_id: string; slot: unknown };

export class VoiceSession {
  constructor(emit: (event: VoiceEvent) => void, cues?: boolean);
  analysis?: AnalyserNode;
  start(): Promise<void>;
  end(message?: string, sound?: boolean): void;
  setMuted(value: boolean): boolean;
}
