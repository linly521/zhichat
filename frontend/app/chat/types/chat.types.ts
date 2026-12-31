export interface ToolCall {
  id: string | null;
  name: string;
  args: Record<string, unknown>;
  result?: string;
}

export interface Message {
  id: string;
  type: "user" | "ai" | "tool";
  content: string;
  toolCall?: { calls: ToolCall[] };
  status?: "streaming" | "complete" | "stopped" | "error";
}

export interface ChatSession {
  threadId: string;
  name: string;
  agentId: string;
  lastUpdated: number;
}

export type ThreadMessages = Record<string, Message[]>;
