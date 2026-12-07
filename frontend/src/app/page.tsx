import Link from "next/link";

import { BackendStatus } from "@/components/backend-status";
import { Library } from "@/components/library";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col items-start gap-8 px-6 py-16">
      <header className="space-y-2">
        <h1 className="text-4xl font-semibold tracking-tight">EchoLens</h1>
        <p className="text-lg text-zinc-600 dark:text-zinc-400">
          Ask your video and podcast archive anything. Get answers that jump to the exact second.
        </p>
        <Link
          href="/ask"
          className="inline-block rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-zinc-900"
        >
          Ask the archive →
        </Link>
      </header>
      <Library />
      <BackendStatus />
    </main>
  );
}
