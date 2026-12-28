import type { NextConfig } from "next";

// 화면 주소의 /api 요청을 Backend API로 넘긴다. 배포 주소는 Vercel 환경 변수로 넣는다.
const apiOrigin = process.env.API_ORIGIN;

const nextConfig: NextConfig = {
  async rewrites() {
    if (!apiOrigin) return [];
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
};

export default nextConfig;
