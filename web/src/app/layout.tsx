import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "True Choice · Dealer Dashboard",
  description: "WhatsApp Lead & Yard Stock CRM",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
