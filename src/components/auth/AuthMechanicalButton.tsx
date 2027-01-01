import React from "react";

export type AuthMechanicalButtonProps =
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: "primary" | "ivory";
  };

export function AuthMechanicalButton({
  variant = "primary",
  className = "",
  type = "button",
  children,
  ...rest
}: AuthMechanicalButtonProps) {
  return (
    <button
      type={type}
      className={`dl1-mech-btn is-${variant} ${className}`.trim()}
      {...rest}
    >
      {children}
    </button>
  );
}
