import React from "react";
import { AuthCRTDisplay } from "./AuthCRTDisplay";

export type ConnectionState = "online" | "offline" | "checking";

export function AuthHardwareShell({
  status = "checking",
  ledTone = "amber",
  panelLabel = "ACCESS TERMINAL",
  heading,
  subtitle,
  children,
}: {
  status?: ConnectionState;
  ledTone?: "amber" | "green" | "red";
  panelLabel?: string;
  heading: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  const statusLabel =
    status === "online"
      ? "SYSTEM ONLINE"
      : status === "offline"
        ? "SYSTEM OFFLINE"
        : "CHECKING STATUS";

  return (
    <div className="dl1-auth-backdrop">
      <div className="dl1-enclosure">
        {/* Physical Hardware Header */}
        <header className="dl1-hw-header">
          <span className="dl1-screw dl1-screw-tl" aria-hidden="true" />
          <span className="dl1-screw dl1-screw-tr" aria-hidden="true" />

          <div className="dl1-hw-brand">
            <img
              src="/favicon-128.png"
              alt="DecisionLab logo"
              className="dl1-hw-logo"
              width={44}
              height={44}
            />
            <span className="dl1-hw-wordmark">DecisionLab</span>
            <span className="dl1-hw-nameplate" aria-label="Model DL-1">
              <i className="dl1-plate-screw" aria-hidden="true" />
              <span>DL-1</span>
              <i className="dl1-plate-screw" aria-hidden="true" />
            </span>
          </div>

          <span className="dl1-hw-header-seam" aria-hidden="true" />

          <div className="dl1-hw-status-group">
            <span
              className={`dl1-status-led is-${status}`}
              aria-hidden="true"
            />
            <span className="dl1-status-text" role="status">
              {statusLabel}
            </span>
            <div className="dl1-vent-slots" aria-hidden="true">
              <span />
              <span />
              <span />
            </div>
          </div>
        </header>

        {/* Main Dual-Panel Enclosure */}
        <div className="dl1-body">
          <span className="dl1-screw dl1-screw-bl" aria-hidden="true" />
          <span className="dl1-screw dl1-screw-br" aria-hidden="true" />
          <span className="dl1-screw dl1-screw-btl" aria-hidden="true" />
          <span className="dl1-screw dl1-screw-btr" aria-hidden="true" />

          <AuthCRTDisplay />

          <section className="dl1-access-panel" aria-label={heading}>
            <div className="dl1-panel-eyebrow">
              <span
                className={`dl1-panel-led is-${ledTone}`}
                aria-hidden="true"
              />
              <span>{panelLabel}</span>
            </div>
            <div className="dl1-panel-rule" aria-hidden="true" />
            <h1 className="dl1-panel-heading">{heading}</h1>
            {subtitle && <p className="dl1-panel-subtitle">{subtitle}</p>}
            {children}
          </section>
        </div>
      </div>
    </div>
  );
}
