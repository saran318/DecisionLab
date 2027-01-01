import React from "react";
import { RotatingTagline } from "./RotatingTagline";

/** Pixel-style amber "DL" monogram rendered as a crisp, lightweight SVG. */
function PixelDLMonogram() {
  return (
    <svg
      className="dl1-pixel-dl"
      viewBox="0 0 13 7"
      shapeRendering="crispEdges"
      role="img"
      aria-label="DL"
    >
      {/* D */}
      <rect x="0" y="0" width="5" height="1" />
      <rect x="0" y="1" width="1" height="5" />
      <rect x="5" y="1" width="1" height="5" />
      <rect x="0" y="6" width="5" height="1" />
      {/* L */}
      <rect x="8" y="0" width="1" height="6" />
      <rect x="8" y="6" width="5" height="1" />
    </svg>
  );
}

export function AuthCRTDisplay() {
  return (
    <div className="dl1-crt-column">
      <div className="dl1-crt-bezel">
        <div className="dl1-crt-screen">
          <div className="dl1-crt-reflection" aria-hidden="true" />
          <div className="dl1-crt-scanlines" aria-hidden="true" />
          <div className="dl1-crt-content">
            <PixelDLMonogram />
            <RotatingTagline />
          </div>
        </div>
      </div>

      <div className="dl1-crt-footer" aria-hidden="true">
        <div className="dl1-speaker-grille">
          {Array.from({ length: 24 }).map((_, i) => (
            <span key={i} className="dl1-speaker-dot" />
          ))}
        </div>
        <span className="dl1-footer-divider" />
        <span className="dl1-footer-groove" />
      </div>
    </div>
  );
}
