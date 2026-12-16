import type {
  ChannelAdapter,
  ChannelCapabilities,
  ChannelType,
  InboundMessage,
  MediaAttachment,
  OutboundMessage,
  QuickReply,
  RoutingTrace,
} from "./types";

function nowIso(): string {
  return new Date().toISOString();
}

export const webAdapter: ChannelAdapter = {
  channel: "web",
  capabilities(): ChannelCapabilities {
    return {
      maxTextLength: 8000,
      maxQuickReplies: 10,
      supportsMarkdown: true,
      supportsAttachments: true,
      supportsUrlButtons: true,
    };
  },
  parseInbound(payload: Record<string, unknown>): InboundMessage {
    const userId = String(payload.user_id ?? payload.session_user_id ?? "").trim();
    if (!userId) {
      throw new Error("Web payload requires 'user_id'.");
    }
    const conversationId = String(payload.conversation_id ?? payload.session_id ?? userId).trim();
    const postback = payload.postback_payload ?? payload.action;
    const text = String(payload.text ?? payload.message ?? postback ?? "").trim();
    if (!text) {
      throw new Error("Web payload must include 'text' or 'postback_payload'.");
    }
    return {
      messageId: String(payload.message_id ?? `web_${conversationId}`),
      channel: "web",
      userId,
      conversationId,
      text,
      timestamp: String(payload.timestamp ?? nowIso()),
      attachments: [],
      postbackPayload: postback ? String(postback) : undefined,
      metadata: (payload.metadata as Record<string, unknown>) ?? {},
      rawPayload: payload,
    };
  },
  formatOutbound(message: OutboundMessage): Record<string, unknown> {
    return {
      channel: "web",
      conversation_id: message.conversationId,
      text: message.text,
      format: "markdown",
      quick_replies: message.quickReplies.slice(0, 10).map((qr) => ({
        label: qr.label,
        payload: qr.payload,
        action_type: qr.actionType,
        ...(qr.url ? { url: qr.url } : {}),
      })),
      reply_to_message_id: message.replyToMessageId,
    };
  },
};

export const telegramAdapter: ChannelAdapter = {
  channel: "telegram",
  capabilities(): ChannelCapabilities {
    return {
      maxTextLength: 4096,
      maxQuickReplies: 8,
      supportsMarkdown: true,
      supportsAttachments: true,
      supportsUrlButtons: true,
    };
  },
  parseInbound(payload: Record<string, unknown>): InboundMessage {
    const callback = payload.callback_query as Record<string, unknown> | undefined;
    if (callback && typeof callback === "object") {
      const sender = (callback.from as Record<string, unknown>) ?? {};
      const msg = (callback.message as Record<string, unknown>) ?? {};
      const chat = (msg.chat as Record<string, unknown>) ?? {};
      const userId = String(sender.id ?? "").trim();
      const chatId = String(chat.id ?? userId).trim();
      const data = String(callback.data ?? "").trim();
      if (!userId || !data) {
        throw new Error("Telegram callback_query requires 'from.id' and 'data'.");
      }
      return {
        messageId: String(callback.id ?? payload.update_id ?? `tg_cb_${chatId}`),
        channel: "telegram",
        userId,
        conversationId: chatId,
        text: data,
        timestamp: nowIso(),
        attachments: [],
        postbackPayload: data,
        metadata: { update_id: payload.update_id, username: sender.username },
        rawPayload: payload,
      };
    }

    const msg = (payload.message ?? payload.edited_message) as Record<string, unknown> | undefined;
    if (!msg || typeof msg !== "object") {
      throw new Error("Telegram update must contain 'message' or 'callback_query'.");
    }
    const sender = (msg.from as Record<string, unknown>) ?? {};
    const chat = (msg.chat as Record<string, unknown>) ?? {};
    const userId = String(sender.id ?? chat.id ?? "").trim();
    const chatId = String(chat.id ?? userId).trim();
    const text = String(msg.text ?? msg.caption ?? "").trim();
    if (!userId || !text) {
      throw new Error("Telegram message requires 'from.id' and 'text'.");
    }
    return {
      messageId: String(msg.message_id ?? payload.update_id ?? `tg_${chatId}`),
      channel: "telegram",
      userId,
      conversationId: chatId,
      text,
      timestamp:
        typeof msg.date === "number" ? new Date(msg.date * 1000).toISOString() : nowIso(),
      attachments: [],
      metadata: {
        update_id: payload.update_id,
        username: sender.username,
        chat_type: chat.type,
      },
      rawPayload: payload,
    };
  },
  formatOutbound(message: OutboundMessage): Record<string, unknown> {
    const rows: Array<Array<Record<string, string>>> = [];
    let currentRow: Array<Record<string, string>> = [];
    for (const qr of message.quickReplies.slice(0, 8)) {
      const btn: Record<string, string> =
        qr.actionType === "url" && qr.url
          ? { text: qr.label, url: qr.url }
          : { text: qr.label, callback_data: qr.payload.slice(0, 64) };
      currentRow.push(btn);
      if (currentRow.length === 2) {
        rows.push(currentRow);
        currentRow = [];
      }
    }
    if (currentRow.length > 0) {
      rows.push(currentRow);
    }

    return {
      chat_id: message.conversationId,
      text: message.text.slice(0, 4096),
      parse_mode: "Markdown",
      ...(rows.length > 0 ? { reply_markup: { inline_keyboard: rows } } : {}),
    };
  },
};

export const rcsAdapter: ChannelAdapter = {
  channel: "rcs",
  capabilities(): ChannelCapabilities {
    return {
      maxTextLength: 3072,
      maxQuickReplies: 11,
      supportsMarkdown: false,
      supportsAttachments: true,
      supportsUrlButtons: true,
    };
  },
  parseInbound(payload: Record<string, unknown>): InboundMessage {
    const sender = String(payload.senderPhoneNumber ?? payload.msisdn ?? "").trim();
    if (!sender) {
      throw new Error("RCS payload requires 'senderPhoneNumber' or 'msisdn'.");
    }
    const conversationId = String(payload.conversationId ?? sender).trim();
    const suggestion = payload.suggestionResponse as Record<string, unknown> | undefined;
    const postback = suggestion ? String(suggestion.postbackData ?? "").trim() || undefined : undefined;
    const text = String(payload.text ?? suggestion?.text ?? postback ?? "").trim();
    const attachments: MediaAttachment[] = [];

    if (!text && attachments.length === 0) {
      throw new Error("RCS payload must contain 'text' or 'suggestionResponse'.");
    }

    return {
      messageId: String(payload.messageId ?? `rcs_${conversationId}`),
      channel: "rcs",
      userId: sender,
      conversationId,
      text,
      timestamp: String(payload.sendTime ?? nowIso()),
      attachments,
      postbackPayload: postback,
      metadata: {
        agent_id: payload.agentId ?? "omnichannel-agent",
        event_type: payload.eventType ?? "TEXT",
      },
      rawPayload: payload,
    };
  },
  formatOutbound(message: OutboundMessage): Record<string, unknown> {
    const suggestions = message.quickReplies.slice(0, 11).map((qr) =>
      qr.actionType === "url" && qr.url
        ? {
            action: {
              text: qr.label.slice(0, 25),
              postbackData: qr.payload,
              openUrlAction: { url: qr.url },
            },
          }
        : {
            reply: {
              text: qr.label.slice(0, 25),
              postbackData: qr.payload,
            },
          },
    );

    return {
      msisdn: message.conversationId,
      agentId: "omnichannel-agent",
      contentMessage: {
        text: message.text.slice(0, 3072),
        ...(suggestions.length > 0 ? { suggestions } : {}),
      },
    };
  },
};

export const ADAPTER_REGISTRY: Record<ChannelType, ChannelAdapter> = {
  web: webAdapter,
  telegram: telegramAdapter,
  rcs: rcsAdapter,
};

export function runDemoAgent(inbound: InboundMessage): OutboundMessage {
  const lowered = inbound.text.toLowerCase();
  let text: string;
  let quickReplies: QuickReply[];

  if (lowered.includes("order") || inbound.postbackPayload === "CHECK_ORDER") {
    text =
      "Status pesanan #INV-2026-881: Sedang dalam pengiriman (estimasi tiba besok). Konteks percakapan tetap tersinkronisasi lintas Web, Telegram, dan RCS.";
    quickReplies = [
      { label: "Lacak Kurir", payload: "TRACK_COURIER", actionType: "postback" },
      { label: "Menu Utama", payload: "/start", actionType: "postback" },
    ];
  } else if (lowered.includes("halo") || lowered.includes("hello") || lowered.includes("/start")) {
    text = `Halo! Saya OmniAgent. Pesan dari ${inbound.channel.toUpperCase()} telah dinormalisasi ke skema kanonik tanpa lock-in API tunggal.`;
    quickReplies = [
      { label: "Cek Status Order", payload: "CHECK_ORDER", actionType: "postback" },
      { label: "Bantuan Agent", payload: "HUMAN_HANDOFF", actionType: "postback" },
      {
        label: "Dokumentasi",
        payload: "OPEN_DOCS",
        actionType: "url",
        url: "https://github.com",
      },
    ];
  } else {
    text = `[OmniAgent | ${inbound.channel}] Menerima: "${inbound.text}". Siap dikirim ulang ke kanal mana saja lewat failover adapter.`;
    quickReplies = [
      { label: "Cek Status Order", payload: "CHECK_ORDER", actionType: "postback" },
      { label: "Bantuan Agent", payload: "HUMAN_HANDOFF", actionType: "postback" },
    ];
  }

  return {
    conversationId: inbound.conversationId,
    text,
    quickReplies,
    attachments: [],
    replyToMessageId: inbound.messageId,
    metadata: { sourceChannel: inbound.channel },
  };
}

export function routeChannelPayload(
  channel: ChannelType,
  rawPayload: Record<string, unknown>,
): RoutingTrace {
  const adapter = ADAPTER_REGISTRY[channel];
  const inbound = adapter.parseInbound(rawPayload);
  const outbound = runDemoAgent(inbound);

  return {
    canonicalUserId: `${channel}:${inbound.userId}`,
    inbound,
    outbound,
    formattedOutbound: adapter.formatOutbound(outbound),
    crossChannelPreviews: {
      web: webAdapter.formatOutbound({ ...outbound, conversationId: `web_${inbound.userId}` }),
      telegram: telegramAdapter.formatOutbound({ ...outbound, conversationId: "1001" }),
      rcs: rcsAdapter.formatOutbound({ ...outbound, conversationId: "+6281234567890" }),
    },
  };
}

export function buildSamplePayload(channel: ChannelType, text: string): Record<string, unknown> {
  if (channel === "web") {
    return {
      user_id: "usr_web_01",
      conversation_id: "conv_web_01",
      text,
      metadata: { origin: "web-widget" },
    };
  }
  if (channel === "telegram") {
    return {
      update_id: 9001,
      message: {
        message_id: 42,
        from: { id: 5510293, first_name: "Naza", username: "naza_dev" },
        chat: { id: 5510293, type: "private" },
        date: 1797440000,
        text,
      },
    };
  }
  return {
    agentId: "omnichannel-agent",
    senderPhoneNumber: "+6281234567890",
    conversationId: "+6281234567890",
    messageId: "rcs_msg_001",
    eventType: "TEXT",
    text,
  };
}
