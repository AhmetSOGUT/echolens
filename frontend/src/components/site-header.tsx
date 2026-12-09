"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { LibraryIcon, MessageIcon } from "@/components/ui";

const NAV = [
  { href: "/", label: "Sources", icon: LibraryIcon, current: (path: string) => path === "/" || path.startsWith("/sources") },
  { href: "/ask", label: "Ask", icon: MessageIcon, current: (path: string) => path.startsWith("/ask") },
];

/** The bar at the top of every screen: a link that skips it, the name, and the screens. */
export function SiteHeader() {
  const path = usePathname();
  return (
    <>
      <a
        href="#content"
        className="sr-only z-50 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-on-primary focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-40 border-b border-border bg-surface/90 backdrop-blur">
        <div className="mx-auto flex h-14 w-full max-w-screen-2xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          <Link href="/" className="flex items-center gap-2 rounded-md font-semibold tracking-tight text-fg">
            <Logo />
            EchoLens
          </Link>
          <nav aria-label="Main">
            <ul className="flex items-center gap-1">
              {NAV.map(({ href, label, icon: Icon, current }) => {
                const active = current(path);
                return (
                  <li key={href}>
                    <Link
                      href={href}
                      aria-current={active ? "page" : undefined}
                      className={`flex min-h-10 items-center gap-1.5 rounded-lg px-3 text-sm font-medium transition-colors ${
                        active ? "bg-surface-muted text-fg" : "text-fg-muted hover:bg-surface-muted hover:text-fg"
                      }`}
                    >
                      <Icon className="size-4" />
                      {label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>
        </div>
      </header>
    </>
  );
}

/** A lens over a sound wave. */
function Logo() {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className="size-6 text-primary" fill="none">
      <circle cx="10.5" cy="10.5" r="7.5" stroke="currentColor" strokeWidth="2.2" />
      <path d="m16 16 5 5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
      <path
        d="M6.5 10.5h1l1-2.5 2 5 2-4 1 1.5h1"
        stroke="var(--accent)"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
