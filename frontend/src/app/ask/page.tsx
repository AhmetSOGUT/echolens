import { Suspense } from "react";

import { AskView } from "@/components/ask-view";

export default function AskPage() {
  return (
    <main id="content" tabIndex={-1} className="flex w-full flex-1 outline-none">
      {/* The open conversation comes from the URL, which is only known in the browser. */}
      <Suspense>
        <AskView />
      </Suspense>
    </main>
  );
}
