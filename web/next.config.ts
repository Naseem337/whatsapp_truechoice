import type { NextConfig } from "next";

// The site is built to plain files (web/out) that the bot server itself serves at "/", so there is
// one Railway service and one address. Security headers are set by the bot server (app/main.py).
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true, // /leads/ -> leads/index.html, which the bot server finds as a folder page
  images: { unoptimized: true },
  reactStrictMode: true,
  experimental: {
    cpus: 2,
  },
};

export default nextConfig;
