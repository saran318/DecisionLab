import { Link } from "react-router-dom";

const FOOTER_LINKS = [
  { to: "/about", label: "About" },
  { to: "/how-it-works", label: "How It Works" },
  { to: "/faq", label: "FAQ" },
  { to: "/privacy", label: "Privacy" },
  { to: "/terms", label: "Terms" },
  { to: "/ai-usage-policy", label: "AI Usage" },
  { to: "/contact", label: "Contact" },
];

export function SiteFooter() {
  return (
    <footer className="dl1-footer" aria-label="Site footer">
      <nav className="dl1-footer-links" aria-label="Footer navigation">
        {FOOTER_LINKS.map((item) => (
          <Link key={item.to} to={item.to}>
            {item.label}
          </Link>
        ))}
      </nav>
    </footer>
  );
}
