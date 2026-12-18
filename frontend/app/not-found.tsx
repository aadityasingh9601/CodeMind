import Link from "next/link";

export default function NotFound() {
  return (
    <main className="flex flex-1 items-center justify-center px-5">
      <div className="max-w-sm text-center">
        <p className="text-xs font-semibold uppercase tracking-[0.09em] text-muted">
          404
        </p>
        <h1 className="mt-2 text-xl font-semibold tracking-[-0.02em] text-foreground">
          This page doesn&apos;t exist
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          The link may be out of date. Head back and connect a repository to
          keep going.
        </p>
        <Link
          href="/upload-repo"
          className="mt-6 inline-flex h-10 items-center rounded-md bg-accent px-4 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent-hover"
        >
          Go to setup
        </Link>
      </div>
    </main>
  );
}
