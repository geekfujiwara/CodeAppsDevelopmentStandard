"""スキルを PR 先リポジトリへ公開する（clone → branch → copy → validate → commit → push → PR）。

作業ディレクトリ（スキルを編集している場所）と PR 先リポジトリが**別**でも動く。
PR 先リポジトリを一時 clone し、対象スキルディレクトリと指定の集約ファイルをコピーして PR を作る。
既存の同名ブランチ/PR があれば**更新**する（新規 PR を切らない）。

前提: Git / GitHub CLI（gh, 認証済み）/ Python 3。`validate_skill.py` と同じフォルダに置く。

使い方:
  python publish_skill.py --skill copilot-studio-v2
  python publish_skill.py --skill copilot-studio-v2 --extra .github/skills/README.md --extra .github/agents/Foo.agent.md
  python publish_skill.py --skill foundry-autopilot --remove .github/skills/copilot-sdk   # スキル統合時の旧フォルダ削除
  python publish_skill.py --skill copilot-studio-v2 --dry-run     # push/PR せず検証まで

設定（引数 > .env > 既定）:
  SKILL_PR_REPO        PR 先 owner/repo（必須）
  SKILL_PR_BASE_BRANCH ベースブランチ（既定 main）
  SKILLS_DIR           スキル配置ディレクトリ（既定 .github/skills）

終了コード: 成功 0 / 検証エラー・前提不足 1。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass

DEFAULT_SKILLS_DIR = ".github/skills"
DEFAULT_BASE = "main"
HERE = Path(__file__).resolve().parent
COPILOT_TRAILER = "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"


def load_env(start: Path) -> None:
    for parent in [start, *start.parents]:
        envf = parent / ".env"
        if envf.is_file():
            for line in envf.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
            return


def run(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    # Windows の cp932 既定エンコードでの UnicodeDecodeError を避けるため utf-8 を明示（manage_skill_pr.py と同様）。
    res = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and res.returncode != 0:
        sys.exit(f"コマンド失敗: {' '.join(args)}\n{res.stderr.strip() or res.stdout.strip()}")
    return res


def gh(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    exe = shutil.which("gh")
    if not exe:
        sys.exit("GitHub CLI(gh) が見つかりません。'gh auth login' を確認してください。")
    return run([exe, *args], check=check)


def git_identity() -> tuple[str, str]:
    """gh のログインユーザーから commit 用の name / noreply email を解決する。"""
    try:
        login = gh(["api", "user", "--jq", ".login"]).stdout.strip()
        uid = gh(["api", "user", "--jq", ".id"]).stdout.strip()
        if login:
            return login, f"{uid}+{login}@users.noreply.github.com" if uid else f"{login}@users.noreply.github.com"
    except SystemExit:
        pass
    return "skill-bot", "skill-bot@users.noreply.github.com"


def remote_branch_exists(repo: str, branch: str) -> bool:
    res = gh(["api", f"repos/{repo}/branches/{branch}", "--silent"], check=False)
    return res.returncode == 0


def open_pr_for_branch(repo: str, branch: str) -> str | None:
    """branch に紐づくオープン PR の URL を返す（無ければ None）。

    ブランチの物理的な存在有無だけで「更新 or 新規」を判断すると、
    マージ/クローズ済みで放置された同名ブランチ（後続の他 PR で main が進んでいる）を
    誤って再利用し、意図しない大量の差分（他 PR で main に取り込み済みの変更が
    「変更あり」として再表示される等）を含む PR になってしまう。
    そのため「更新」とみなすのは**オープン PR が実在する場合のみ**とする。
    """
    res = gh(["pr", "list", "--repo", repo, "--head", branch, "--state", "open",
              "--json", "url"], check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return None
    import json as _json
    prs = _json.loads(res.stdout)
    return prs[0]["url"] if prs else None


BUILD_DIRS = {"bin", "obj", "publish", "node_modules", "dist", "__pycache__", ".vite"}
BUILD_SUFFIXES = {".dll", ".exe", ".pdb", ".so", ".dylib", ".pyc", ".nupkg"}


def staged_problems(name_status: str, removes: list[str]) -> dict[str, list[str]]:
    """`git diff --cached --name-status` から、--remove で指定していない削除と、ビルド出力らしい追加を拾う。"""
    removed_prefixes = [r.strip("/").replace("\\", "/") for r in removes]
    deleted: list[str] = []
    build: list[str] = []
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        kind, path = parts[0], parts[-1]
        if kind.startswith("D"):
            if not any(path == p or path.startswith(p + "/") for p in removed_prefixes):
                deleted.append(path)
        elif kind[:1] in {"A", "M", "R", "C"}:
            segments = path.split("/")
            if any(s in BUILD_DIRS for s in segments[:-1]) or Path(path).suffix.lower() in BUILD_SUFFIXES:
                build.append(path)
    return {"deleted": deleted, "build": build}


def stale_overwrites(modified: list[tuple[str, float, float]], slack: float = 120.0) -> list[str]:
    """上書きしようとしているファイルのうち、PR 先（既存 PR のブランチ／ベース）での最後の変更が、手元のファイルの更新より新しいもの。

    modified は (パス, PR 先での最後のコミット時刻, 手元のファイルの更新時刻)（どちらも UNIX 秒）。
    手元のファイルがその変更より前のままなら、コピーで PR 先の変更を黙って巻き戻す（削除は staged_problems が止めるが、
    両方にあるファイルの書き換えは止まらない）。手元で後から編集したファイルは通す（slack 秒の時計のずれは許す）。
    """
    return [path for path, remote, local in modified if remote > local + slack]


# テンプレートの配布用の入口（引数・計画表示・事前チェック）。稼働中のプロジェクトから書き戻すと消えやすい（troubleshooting #27）
ENTRYPOINT_PATTERNS = re.compile(
    r"add_argument\(|parser\.error\(|ArgumentParser\(|--apply|--dry-run|--seed-demo|TEMPLATE_PREFIX|raise RuntimeError\(|sys\.exit\(|process\.exit\("
)


def removed_template_entrypoints(unified_diff: str) -> list[str]:
    """`git diff --cached -U0` から、templates/ 配下で削除され、同じファイルに戻っていない入口の行を拾う。"""
    removed: dict[str, list[str]] = {}
    added: dict[str, set[str]] = {}
    current = ""
    for line in unified_diff.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else ""
            continue
        if line.startswith("--- ") or "/templates/" not in f"/{current}":
            continue
        if line.startswith("-") and ENTRYPOINT_PATTERNS.search(line):
            removed.setdefault(current, []).append(line[1:].strip())
        elif line.startswith("+"):
            added.setdefault(current, set()).add(line[1:].strip())
    findings: list[str] = []
    for path, lines in removed.items():
        for text in lines:
            if text not in added.get(path, set()):
                findings.append(f"{path}: {text[:120]}")
    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description="スキルを PR 先リポジトリへ公開する")
    ap.add_argument("--skill", required=True, help="公開するスキル名（フォルダ名）")
    ap.add_argument("--repo", help="PR 先 owner/repo（既定: .env SKILL_PR_REPO）")
    ap.add_argument("--base", help="ベースブランチ（既定: SKILL_PR_BASE_BRANCH または main）")
    ap.add_argument("--branch", help="作業ブランチ名（既定: skill/<skill>）")
    ap.add_argument("--skills-dir", help="スキル配置ディレクトリ（既定: SKILLS_DIR または .github/skills）")
    ap.add_argument("--extra", action="append", default=[], help="同時に反映する集約ファイル（リポジトリルート相対。複数可）")
    ap.add_argument("--remove", action="append", default=[], help="PR 先で削除するファイル / ディレクトリ（リポジトリ ルート相対。スキル統合で旧フォルダを畳むときに使う。複数可）")
    ap.add_argument("--title", help="PR タイトル（既定: 自動生成）")
    ap.add_argument("--body", help="PR 本文（既定: 自動生成）")
    ap.add_argument("--dry-run", action="store_true", help="push / PR を行わず検証まで")
    ap.add_argument("--allow-delete", action="store_true", help="--remove 以外の削除を許す（既定は削除があれば止める）")
    ap.add_argument("--allow-build-output", action="store_true", help="bin / obj / dll / exe などのビルド出力の追加を許す")
    ap.add_argument("--allow-overwrite", action="store_true", help="PR 先で手元より後に変更されたファイルの上書きを許す（既定は止める）")
    ap.add_argument("--allow-entrypoint-change", action="store_true", help="templates/ の引数・事前チェックの行の削除を許す（既定は止める）")
    args = ap.parse_args()

    here = Path.cwd()
    load_env(here)
    repo = args.repo or os.environ.get("SKILL_PR_REPO", "")
    base = args.base or os.environ.get("SKILL_PR_BASE_BRANCH", DEFAULT_BASE)
    skills_dir = Path(args.skills_dir or os.environ.get("SKILLS_DIR", DEFAULT_SKILLS_DIR))
    branch = args.branch or f"skill/{args.skill}"

    if not repo or "/" not in repo:
        sys.exit("SKILL_PR_REPO（または --repo）に owner/repo を指定してください。")

    src_skill = skills_dir / args.skill
    if not (src_skill / "SKILL.md").is_file():
        sys.exit(f"スキルが見つからない: {src_skill}/SKILL.md")

    # 1) ローカル検証（push 前に必ず）
    print(f"[1/6] ローカル検証: {src_skill}")
    vres = run([sys.executable, str(HERE / "validate_skill.py"), str(src_skill)], check=False)
    print(vres.stdout.strip())
    if vres.returncode != 0:
        sys.exit("検証エラーがあります。修正してから再実行してください。")

    # 2) PR 先を一時 clone
    tmp = Path(tempfile.mkdtemp(prefix="skillpr_"))
    clone = tmp / "repo"
    print(f"[2/6] clone {repo} → {clone}")
    gh(["repo", "clone", repo, str(clone), "--", "--depth", "1", "--branch", base])

    # 3) ブランチ作成 or 既存更新
    #    「更新」扱いにするのはオープン PR がある場合のみ（★ 重要）。
    #    オープン PR が無いのに同名ブランチだけ残っている（マージ/クローズ済みで未削除）場合は
    #    stale ブランチとみなし、ベース（main）から作り直す。
    open_pr = open_pr_for_branch(repo, branch)
    exists = open_pr is not None
    if exists:
        print(f"[3/6] 既存オープン PR のブランチを更新: {branch} ({open_pr})")
        # ★ `git fetch origin <branch>` だけではリモート追跡参照しか作られず、
        #   直後の `git checkout <branch>` が「ローカルブランチが存在しない」で失敗する。
        #   明示的なリフスペックでローカルブランチを作成してから checkout する。
        run(["git", "fetch", "origin", f"{branch}:{branch}"], cwd=clone)
        run(["git", "checkout", branch], cwd=clone)
    else:
        if remote_branch_exists(repo, branch):
            print(f"[3/6] 古い同名ブランチ（オープン PR なし）を検出 → {base} から作り直し: {branch}")
            if not args.dry_run:
                gh(["api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{branch}"], check=False)
        else:
            print(f"[3/6] 新規ブランチ: {branch}")
        run(["git", "checkout", "-b", branch], cwd=clone)

    # 4) スキル + 集約ファイルをコピー
    print("[4/6] 差分を反映")
    dst_skill = clone / skills_dir / args.skill
    if dst_skill.exists():
        shutil.rmtree(dst_skill)
    shutil.copytree(src_skill, dst_skill, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in args.extra:
        srcf = here / extra
        if not srcf.is_file():
            sys.exit(f"--extra のファイルが無い: {srcf}")
        dstf = clone / extra
        dstf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(srcf, dstf)
        print(f"   + {extra}")

    # スキルを統合したとき、新しいスキルのコピーだけでは旧フォルダが PR 先に残る。
    # 残るとエージェントは両方を読める状態で、古い手順を正常系として拾ってしまう。
    for target in args.remove:
        rel = Path(target)
        if rel.is_absolute() or ".." in rel.parts:
            sys.exit(f"--remove はリポジトリ ルート相対のパスを指定してください: {target}")
        victim = clone / rel
        if victim.is_dir():
            shutil.rmtree(victim)
            print(f"   - {target}/")
        elif victim.exists():
            victim.unlink()
            print(f"   - {target}")
        else:
            print(f"   . {target}（PR 先に存在しないためスキップ）")

    # 5) clone 側で再検証（push 前スキャン）
    print("[5/6] clone 側で再検証")
    vres2 = run([sys.executable, str(HERE / "validate_skill.py"), str(dst_skill)], check=False)
    print(vres2.stdout.strip())
    if vres2.returncode != 0:
        sys.exit("clone 側の検証でエラー。push を中止しました。")

    name, email = git_identity()
    run(["git", "-c", f"user.name={name}", "-c", f"user.email={email}", "add", "-A"], cwd=clone)
    status = run(["git", "status", "--short"], cwd=clone).stdout.strip()
    if not status:
        print("変更がありません（既に最新）。終了します。")
        shutil.rmtree(tmp, ignore_errors=True)
        return 0
    print(status)

    # スキル フォルダは「消してからローカルをコピー」で反映するため、次の 2 つがそのまま PR に入る（実際に起きた）:
    #   - ローカルに無いだけのファイル（PR 先で別の PR が追加したもの）の削除
    #   - ローカルのビルド出力（.gitignore がローカルに無いと拾う）の追加
    problems = staged_problems(run(["git", "diff", "--cached", "--name-status"], cwd=clone).stdout, args.remove)
    if problems["deleted"] and not args.allow_delete:
        shown = "\n   ".join(problems["deleted"][:20]) + ("\n   …" if len(problems["deleted"]) > 20 else "")
        shutil.rmtree(tmp, ignore_errors=True)
        sys.exit(f"PR 先のファイルを {len(problems['deleted'])} 件削除しようとしています（--remove で指定していない）:\n   {shown}\n"
                 "PR 先で別の PR が追加したファイルの可能性があります。ローカルを PR 先の最新に合わせてから再実行してください。"
                 "本当に削除するなら --remove で指定するか --allow-delete を付けます。")
    if problems["build"] and not args.allow_build_output:
        shown = "\n   ".join(problems["build"][:20]) + ("\n   …" if len(problems["build"]) > 20 else "")
        shutil.rmtree(tmp, ignore_errors=True)
        sys.exit(f"ビルド出力らしいファイルを {len(problems['build'])} 件追加しようとしています:\n   {shown}\n"
                 "ローカルの .gitignore（bin/ obj/ など）を確認してください。意図した追加なら --allow-build-output を付けます。")
    # PR 先で手元より後に変更されたファイルの書き換え（他の人・別の端末が既存 PR のブランチに積んだ変更を、古い手元で巻き戻す）
    if not args.allow_overwrite:
        ref = branch if exists else base
        mods: list[tuple[str, float, float]] = []
        prefix = f"{skills_dir.as_posix().strip('/')}/{args.skill}/"
        for line in run(["git", "diff", "--cached", "--name-status"], cwd=clone).stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2 or not parts[0].startswith("M") or not parts[-1].startswith(prefix):
                continue
            path = parts[-1]
            res = gh(["api", f"repos/{repo}/commits?sha={ref}&path={path}&per_page=1", "--jq", ".[0].commit.committer.date"], check=False)
            stamp = (res.stdout or "").strip()
            if not stamp:
                continue
            remote = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            local_file = src_skill / path[len(prefix):]
            mods.append((path, remote, local_file.stat().st_mtime if local_file.exists() else 0.0))
        stale = stale_overwrites(mods)
        if stale:
            shown = "\n   ".join(stale[:20]) + ("\n   …" if len(stale) > 20 else "")
            shutil.rmtree(tmp, ignore_errors=True)
            sys.exit(f"PR 先（{ref}）で手元より後に変更されたファイルを {len(stale)} 件上書きしようとしています:\n   {shown}\n"
                     "他の人・別の端末の変更を巻き戻す可能性があります。PR 先の最新を手元に取り込んでから再実行してください（troubleshooting #29）。"
                     "手元の内容で上書きしてよいと確認できたら --allow-overwrite を付けます。")
    entrypoints = removed_template_entrypoints(run(["git", "diff", "--cached", "-U0", "--", "*templates/*"], cwd=clone).stdout)
    if entrypoints and not args.allow_entrypoint_change:
        shown = "\n   ".join(entrypoints[:20]) + ("\n   …" if len(entrypoints) > 20 else "")
        shutil.rmtree(tmp, ignore_errors=True)
        sys.exit(f"テンプレートの入口（引数・事前チェック）の行を {len(entrypoints)} 件削除しようとしています:\n   {shown}\n"
                 "稼働中のプロジェクトから書き戻して、テンプレート専用の安全装置を消していないか確認してください（troubleshooting #27）。"
                 "意図した変更なら --allow-entrypoint-change を付けます。")

    title = args.title or f"skill({args.skill}): スキルを追加/更新"
    run(["git", "-c", f"user.name={name}", "-c", f"user.email={email}",
         "commit", "-m", title, "-m", COPILOT_TRAILER], cwd=clone)

    if args.dry_run:
        print(f"[6/6] --dry-run: push / PR はスキップ。作業 clone: {clone}")
        return 0

    # 6) push + PR
    print(f"[6/6] push → PR ({repo})")
    push_res = run(["git", "push", "-u", "origin", branch], cwd=clone, check=False)
    if push_res.returncode != 0:
        # stale ブランチ削除が反映しきっていない等で non-fast-forward になった場合のみ強制上書きする
        # （直前で「オープン PR なし」と確認済みのブランチなので安全）。
        run(["git", "push", "-u", "-f", "origin", branch], cwd=clone)
    if exists:
        # Commits accumulate on an open PR; without this the description keeps the first round only.
        edit = ["pr", "edit", branch, "--repo", repo]
        if args.title:
            edit += ["--title", args.title]
        if args.body:
            edit += ["--body", args.body]
        if len(edit) > 5:
            gh(edit)
        pr = gh(["pr", "view", branch, "--repo", repo, "--json", "url", "--jq", ".url"], check=False)
        print("既存 PR を更新しました:", pr.stdout.strip() or f"(branch {branch})")
    else:
        body = args.body or f"スキル `{args.skill}` を追加/更新します。\n\n- validate_skill.py PASS\n- マージ順: 単独 PR（他のオープン PR と無関係なら番号順で可）"
        pr = gh(["pr", "create", "--repo", repo, "--base", base, "--head", branch,
                 "--title", title, "--body", body])
        print("PR を作成しました:", pr.stdout.strip())

    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
