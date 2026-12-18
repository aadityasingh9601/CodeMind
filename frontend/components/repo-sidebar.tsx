"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  getUserRepos,
  type UserRepo,
} from "@/app/lib/actions/getUserRepos";
import { SpinnerIcon } from "@/components/icons";
import { useSelectedRepo } from "@/hooks/use-selected-repo";
import { writeSelectedRepo } from "@/lib/repo";

/**
 * The signed-in user's uploaded repositories. Selecting one writes the shared
 * selection (localStorage + REPO_CHANGE_EVENT), which the chat transcript
 * resets to in `chat-view`.
 *
 * The list is metadata from `GET /api/repos` for THIS user only — repos are
 * private per user, so nobody else's shows up here.
 */
export function RepoSidebar() {
  const router = useRouter();
  const selected = useSelectedRepo();

  const [repos, setRepos] = useState<UserRepo[]>([]);
  const [repoLimit, setRepoLimit] = useState(2);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      const result = await getUserRepos();
      if (cancelled) return;
      setLoading(false);

      if (!result.ok) {
        setError(result.error);
        return;
      }

      setError("");
      setRepos(result.repos);
      setRepoLimit(result.repoLimit);
    }

    load();
    return () => {
      cancelled = true;
    };
  }, []);

  const atLimit = repos.length >= repoLimit;

  function select(repo: UserRepo) {
    writeSelectedRepo({
      slug: repo.repoName,
      url: repo.url,
      addedAt: repo.createdAt || new Date().toISOString(),
      id: repo.id,
      sha: repo.sha,
      branch: repo.branch,
      fileCount: repo.fileCount,
      totalLines: repo.totalLines,
      description: repo.description,
    });
  }

  return (
    <aside className="hidden w-[248px] shrink-0 flex-col border-r border-border-base bg-surface-subtle/40 md:flex">
      <div className="flex items-center justify-between px-3 pt-4 pb-2">
        <p className="text-xs font-medium uppercase tracking-[0.07em] text-muted">
          Repositories
        </p>
        {!loading && (
          <span className="text-xs text-muted">
            {repos.length} / {repoLimit}
          </span>
        )}
      </div>

      <nav className="scroll-slim flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto px-3 pb-3">
        {loading ? (
          <p className="flex items-center gap-1 px-1 py-2 text-xs text-muted">
            <SpinnerIcon className="h-3.5 w-3.5" />
            Loading…
          </p>
        ) : error ? (
          <div className="px-1 py-2">
            <p className="text-xs leading-relaxed text-muted">{error}</p>
            <button
              type="button"
              onClick={() => {
                setLoading(true);
                setError("");
                getUserRepos().then((result) => {
                  setLoading(false);
                  if (!result.ok) {
                    setError(result.error);
                    return;
                  }
                  setRepos(result.repos);
                  setRepoLimit(result.repoLimit);
                });
              }}
              className="mt-1.5 text-xs font-medium text-foreground underline underline-offset-2 hover:text-accent"
            >
              Try again
            </button>
          </div>
        ) : repos.length === 0 ? (
          <div className="px-1 py-2">
            <p className="text-xs leading-relaxed text-muted">
              No repositories yet. Connect one to start asking grounded questions.
            </p>
            <button
              type="button"
              onClick={() => router.push("/upload-repo")}
              className="mt-1.5 text-xs font-medium text-foreground underline underline-offset-2 hover:text-accent"
            >
              Connect a repo
            </button>
          </div>
        ) : (
          repos.map((repo) => {
            const active = selected?.slug === repo.repoName;
            return (
              <button
                key={repo.repoName}
                type="button"
                onClick={() => select(repo)}
                aria-current={active ? "true" : undefined}
                className={`rounded-md border px-2.5 py-2 text-left transition-colors ${
                  active
                    ? "border-accent/40 bg-accent-subtle"
                    : "border-border-base bg-surface hover:border-border-strong hover:bg-surface-subtle"
                }`}
              >
                <p className="truncate font-mono text-sm font-medium text-foreground">
                  {repo.repoName}
                </p>
                <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
                  {repo.branch ? (
                    <span className="font-mono">{repo.branch}</span>
                  ) : null}
                  {repo.sha ? (
                    <span className="font-mono">@{repo.sha.slice(0, 7)}</span>
                  ) : null}
                  {repo.fileCount > 0 ? (
                    <span>{repo.fileCount.toLocaleString()} files</span>
                  ) : null}
                  {repo.totalLines > 0 ? (
                    <span>{repo.totalLines.toLocaleString()} lines</span>
                  ) : null}
                </p>
              </button>
            );
          })
        )}
      </nav>

      <div className="border-t border-border-base px-3 py-3">
        <button
          type="button"
          onClick={() => router.push("/upload-repo")}
          disabled={atLimit}
          className="w-full rounded-md border border-border-base bg-surface px-3 py-2 text-sm font-medium text-foreground transition-colors hover:border-border-strong hover:bg-surface-subtle disabled:cursor-not-allowed disabled:opacity-50"
        >
          {atLimit ? "Repo limit reached" : "Add repository"}
        </button>
      </div>
    </aside>
  );
}