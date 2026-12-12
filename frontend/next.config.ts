import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.PROMOGUARD_E2E_RUNTIME === "1" ? ".next-e2e" : ".next",
  outputFileTracingRoot: process.cwd(),
};

export default nextConfig;
