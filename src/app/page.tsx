"use client";

import { useId, useMemo, useState } from "react";
import { buildSamplePayload, routeChannelPayload } from "@/lib/adapters";
import type { ChannelType } from "@/lib/types";

const CHANNELS: Array<{ id: ChannelType; label: string }> = [
  { id: "web", label: "Web Widget" },
  { id: "telegram", label: "Telegram Bot" },
  { id: "rcs", label: "RCS Business" },
];

export default function HomePage() {
  const [selectedChannel, setSelectedChannel] = useState<ChannelType>("telegram");
  const [messageText, setMessageText] = useState("Halo, cek order saya");
  const [customJson, setCustomJson] = useState(() =>
    JSON.stringify(buildSamplePayload("telegram", "Halo, cek order saya"), null, 2),
  );
  const [failoverOrder, setFailoverOrder] = useState<ChannelType[]>(["rcs", "telegram", "web"]);

  const textInputId = useId();
  const payloadInputId = useId();

  function handleChannelSwitch(channel: ChannelType) {
    setSelectedChannel(channel);
    setCustomJson(JSON.stringify(buildSamplePayload(channel, messageText), null, 2));
  }

  function handleQuickTextSync(nextText: string) {
    setMessageText(nextText);
    setCustomJson(JSON.stringify(buildSamplePayload(selectedChannel, nextText), null, 2));
  }

  function promoteChannel(channel: ChannelType) {
    setFailoverOrder((prev) => [channel, ...prev.filter((item) => item !== channel)]);
  }

  const simulation = useMemo(() => {
    try {
      const parsed = JSON.parse(customJson) as Record<string, unknown>;
      return { trace: routeChannelPayload(selectedChannel, parsed), error: null };
    } catch (err) {
      return {
        trace: null,
        error: err instanceof Error ? err.message : "Invalid payload JSON.",
      };
    }
  }, [selectedChannel, customJson]);

  return (
    <div className="container">
      <header className="site-header">
        <div>
          <h1>Omnichannel AI Agent Channel Adapter</h1>
          <p className="subtitle">
            Normalize inbound webhooks from Web, Telegram, and RCS into one canonical AI schema
            with cross-channel failover — eliminating single-platform API lock-in.
          </p>
        </div>
        <div className="badge-row" aria-label="Supported channels">
          <span className="badge">Web</span>
          <span className="badge">Telegram</span>
          <span className="badge">RCS</span>
        </div>
      </header>

      <main id="main-content" tabIndex={-1}>
        <div className="grid-main">
          <section className="card" aria-labelledby="inbound-heading">
            <h2 id="inbound-heading">1. Inbound Channel Simulator</h2>

            <div className="channel-tabs" role="group" aria-label="Select inbound channel">
              {CHANNELS.map((ch) => (
                <button
                  key={ch.id}
                  type="button"
                  className="btn"
                  aria-pressed={selectedChannel === ch.id}
                  onClick={() => handleChannelSwitch(ch.id)}
                >
                  {ch.label}
                </button>
              ))}
            </div>

            <div className="field">
              <label htmlFor={textInputId}>Quick Message Text</label>
              <input
                id={textInputId}
                type="text"
                value={messageText}
                onChange={(event) => handleQuickTextSync(event.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor={payloadInputId}>Raw Platform Webhook JSON</label>
              <textarea
                id={payloadInputId}
                value={customJson}
                onChange={(event) => setCustomJson(event.target.value)}
                spellCheck={false}
              />
            </div>

            <div>
              <h3>Failover Priority Order</h3>
              <p className="subtitle">
                Click any channel to promote it as primary delivery target when another API restricts AI bots.
              </p>
              <div className="failover-list">
                {failoverOrder.map((ch, index) => (
                  <button
                    key={ch}
                    type="button"
                    className={`btn ${index === 0 ? "primary" : ""}`}
                    onClick={() => promoteChannel(ch)}
                  >
                    {index + 1}. {ch.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
          </section>

          <section className="card" aria-labelledby="canonical-heading">
            <h2 id="canonical-heading">2. Canonical Inbound &amp; Agent Output</h2>

            {simulation.error ? (
              <div className="error-banner" role="alert">
                {simulation.error}
              </div>
            ) : (
              simulation.trace && (
                <>
                  <h3>Canonical InboundMessage</h3>
                  <pre className="code-block">
                    {JSON.stringify(simulation.trace.inbound, null, 2)}
                  </pre>

                  <h3 style={{ marginBlockStart: "14px" }}>Channel-Agnostic OutboundMessage</h3>
                  <pre className="code-block">
                    {JSON.stringify(simulation.trace.outbound, null, 2)}
                  </pre>
                </>
              )
            )}
          </section>
        </div>

        {simulation.trace && (
          <section className="card" style={{ marginBlockStart: "20px" }} aria-labelledby="outbound-heading">
            <h2 id="outbound-heading">3. Platform-Formatted Outbound Payloads (Zero Lock-In)</h2>
            <div className="grid-main" style={{ marginBlockStart: "12px" }}>
              {CHANNELS.map((ch) => (
                <article key={ch.id}>
                  <h3>
                    {ch.label} {ch.id === selectedChannel ? "(Active)" : "(Failover Ready)"}
                  </h3>
                  <pre className="code-block">
                    {JSON.stringify(simulation.trace.crossChannelPreviews[ch.id], null, 2)}
                  </pre>
                </article>
              ))}
            </div>
          </section>
        )}
      </main>

      <footer className="site-footer">
        POST webhooks to <code>/api/webhook/web</code>, <code>/api/webhook/telegram</code>, or{" "}
        <code>/api/webhook/rcs</code> — or run the Python CLI via{" "}
        <code>python -m omnichannel_adapter serve</code>.
      </footer>
    </div>
  );
}
