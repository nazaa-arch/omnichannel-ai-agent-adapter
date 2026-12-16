export type ChannelType = "web" | "telegram" | "rcs";

export interface MediaAttachment {
  kind: "image" | "audio" | "video" | "file";
  url?: string;
  fileId?: string;
  mimeType?: string;
  filename?: string;
}

export interface QuickReply {
  label: string;
  payload: string;
  actionType: "postback" | "url";
  url?: string;
}

export interface ChannelCapabilities {
  maxTextLength: number;
  maxQuickReplies: number;
  supportsMarkdown: boolean;
  supportsAttachments: boolean;
  supportsUrlButtons: boolean;
}

export interface InboundMessage {
  messageId: string;
  channel: ChannelType;
  userId: string;
  conversationId: string;
  text: string;
  timestamp: string;
  attachments: MediaAttachment[];
  postbackPayload?: string;
  metadata: Record<string, unknown>;
  rawPayload: Record<string, unknown>;
}

export interface OutboundMessage {
  conversationId: string;
  text: string;
  quickReplies: QuickReply[];
  attachments: MediaAttachment[];
  replyToMessageId?: string;
  metadata: Record<string, unknown>;
}

export interface ChannelAdapter {
  readonly channel: ChannelType;
  capabilities(): ChannelCapabilities;
  parseInbound(payload: Record<string, unknown>): InboundMessage;
  formatOutbound(message: OutboundMessage): Record<string, unknown>;
}

export interface RoutingTrace {
  canonicalUserId: string;
  inbound: InboundMessage;
  outbound: OutboundMessage;
  formattedOutbound: Record<string, unknown>;
  crossChannelPreviews: Record<ChannelType, Record<string, unknown>>;
}
