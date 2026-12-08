import { AskView } from "@/components/ask-view";

export default function AskPage() {
  return (
    <main id="content" tabIndex={-1} className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 pt-8 outline-none sm:px-6 sm:pt-12">
      <AskView />
    </main>
  );
}
