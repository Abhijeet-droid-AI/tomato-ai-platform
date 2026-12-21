import type { Metadata } from "next";
import { Sidebar } from "@/components/sidebar";
import { ThemeToggle } from "@/components/theme-toggle";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tomato Nexus",
  description: "Unified Intelligence. Reliable Infrastructure.",
};

const themeScript = `
(function () {
  try {
    var stored = localStorage.getItem("nexus-theme");
    var dark = stored ? stored === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    if (dark) document.documentElement.classList.add("dark");
  } catch (e) {}
})();
`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <div className="min-h-screen lg:grid lg:grid-cols-[248px_1fr]">
          <Sidebar />
          <div className="flex min-h-screen flex-col">
            <header className="flex h-14 items-center justify-between border-b px-5">
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span className="hidden sm:inline">Platform administration</span>
                <span className="rounded border px-1.5 py-0.5 font-mono text-[11px]">
                  {process.env.NODE_ENV === "production" ? "prod build" : "dev build"}
                </span>
              </div>
              <ThemeToggle />
            </header>
            <main className="flex-1 px-5 py-6">{children}</main>
            <footer className="border-t px-5 py-3 text-xs text-muted-foreground">
              Tomato Nexus · Unified Intelligence. Reliable Infrastructure.
            </footer>
          </div>
        </div>
      </body>
    </html>
  );
}
