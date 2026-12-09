import Link from "next/link";

import { BackendStatus } from "@/components/backend-status";
import { Library } from "@/components/library";
import { ArrowRightIcon, buttonClass } from "@/components/ui";

export default function Home() {
  return (
    <main id="content" tabIndex={-1} className="mx-auto w-full max-w-screen-2xl flex-1 space-y-8 px-4 py-8 outline-none sm:px-6 sm:py-12 lg:px-8">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="max-w-2xl space-y-2">
          <h1 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">Your archive</h1>
          <p className="text-base text-pretty text-fg-muted sm:text-lg">
            Ask your video and podcast archive anything. Get answers that jump to the exact second.
          </p>
        </div>
        <Link href="/ask" className={`${buttonClass("primary")} self-start sm:self-auto`}>
          Ask the archive
          <ArrowRightIcon />
        </Link>
      </header>
      <Library aside={<BackendStatus />} />
    </main>
  );
}
