import { BackendStatus } from "@/components/backend-status";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col items-start justify-center gap-8 px-6 py-24">
      <header className="space-y-2">
        <h1 className="text-4xl font-semibold tracking-tight">EchoLens</h1>
        <p className="text-lg text-zinc-600 dark:text-zinc-400">
          Ask your video and podcast archive anything. Get answers that jump to the exact second.
        </p>
      </header>
      <BackendStatus />
    </main>
  );
}
