import type { Metadata } from 'next';
import './globals.css';
import { SiteChrome } from '../components/SiteChrome';

export const metadata: Metadata = {
  title: 'B STATS | B.LEAGUE 非公式ファン統計',
  description: 'B.LEAGUEの公開データをもとにした、非公式の第三者ファン統計ビューア',
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ja">
      <head>
        <link rel="preconnect" href="https://cdn.jsdelivr.net" crossOrigin="anonymous" />
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/gen-interface-jp@0.8.1/cdn/400.css" />
      </head>
      <body>
        <SiteChrome>{children}</SiteChrome>
      </body>
    </html>
  );
}
