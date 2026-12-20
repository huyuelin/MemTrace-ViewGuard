#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

export_v2_pdf() {
    local drawio="/Applications/draw.io.app/Contents/MacOS/draw.io"
    local source="$1" target="$2" log="$3"
    printf '\n== %s\n' "$source" >>"$log"
    if ! "$drawio" --disable-update --export --format pdf --crop --border 4 --theme light \
        --output "$target" "$source" >>"$log" 2>&1; then
        tail -n 35 "$log" >&2
        printf 'draw.io export failed for %s\n' "$source" >&2
        return 1
    fi
    if [[ ! -s "$target" ]]; then
        printf 'draw.io did not produce %s\n' "$target" >&2
        return 1
    fi
}

check_v2_fonts() {
    local fonts
    fonts=$(pdffonts "$1") || return 1
    printf '== pdffonts %s\n%s\n' "$2" "$fonts"
    if ! awk '
        NR <= 2 { next }
        {
            face = $1
            sub(/^[A-Z]+\+/, "", face)
            if (face !~ /^ComicSansMS(-Bold)?$/ ||
                !(($2 == "TrueType" && $4 == "yes") ||
                  ($2 == "CID" && $3 == "TrueType" && $5 == "yes"))) {
                print "Unexpected PDF font " $0 > "/dev/stderr"
                bad = 1
            }
        }
        END { exit (bad || NR < 3) }
    ' <<<"$fonts"; then
        printf 'Expected embedded Comic Sans MS TrueType fonts in %s\n' "$2" >&2
        return 1
    fi
}

print_v2_check() {
    local preview="$1" work="$1/build"
    mkdir -p "$work"
    cat >"$preview/print_check.tex" <<'TEX'
\documentclass[sigconf, nonacm]{acmart}
\usepackage{pvldb}
\usepackage{amsmath}
\usepackage{tabularx}
\usepackage{placeins}

\newcommand{\PrintCheckCopy}{%
  Coding agents carry memory across tasks in notes, summaries, tool logs, and
  workspace files. A note that held for one repository, dependency version, or
  policy can break a fix elsewhere. Benchmarks that reset the agent between
  tasks cannot observe this dependency.\par
  We specify a replay protocol that repeats a probe task with a target item kept,
  deleted, or replaced by a matched decoy. It flags an item when both edits lower
  the failure rate and the decoy rate is close to a memory-free baseline.\par
}

% The first double-column float has no preceding page to queue it from.
\makeatletter
\newcommand{\PlaceFirstPrintFloat}{%
  \begingroup
    \@dblfloatplacement
    \@startdblcolumn
  \endgroup
  \global\@colroom\@colht
  \global\vsize\@colht
  \pagegoal=\@colht
}
\makeatother

\begin{document}
\twocolumn
\pagestyle{plain}
\begin{figure*}[!t]
  \centering
  \includegraphics[width=\textwidth]{figures/v2/fig1_teaser_v2.pdf}
  \Description{Memory written in one context becomes stale when code and data contexts change.}
\end{figure*}
\PlaceFirstPrintFloat
\PrintCheckCopy\PrintCheckCopy
\begin{figure*}[!t]
  \centering
  \includegraphics[width=\textwidth]{figures/v2/fig2_arch_v2.pdf}
  \Description{An online memory path and an offline replay engine.}
\end{figure*}
\newpage
\PrintCheckCopy\PrintCheckCopy
\newpage
\PrintCheckCopy\PrintCheckCopy
\newpage
\PrintCheckCopy\PrintCheckCopy
\end{document}
TEX
    if ! TEXINPUTS="$PWD:${TEXINPUTS-}:" latexmk -norc -pdf -interaction=nonstopmode -halt-on-error \
        -pdflatex='pdflatex -no-shell-escape %O %S' -outdir="$work" "$preview/print_check.tex" \
        >"$work/latexmk.log" 2>&1; then
        tail -n 45 "$work/latexmk.log" >&2
        return 1
    fi
    local page
    for page in 1 2; do
        pdftoppm -png -r 150 -f "$page" -l "$page" -singlefile "$work/print_check.pdf" "$preview/print_check-$page"
        [[ -s "$preview/print_check-$page.png" ]] || return 1
    done
}

figures_v2() (
    local python py v2="figures/v2" preview="figures/v2/preview" name source target stage
    for py in /opt/homebrew/bin/python3 ../submit_acl2027/.venv/bin/python; do
        if [[ -x "$py" ]] && "$py" -I -c 'import PIL' 2>/dev/null; then
            python="$py"
            break
        fi
    done
    if [[ -z "${python-}" ]]; then
        printf '%s\n' 'Python with Pillow is required for --figures-v2.' >&2
        return 1
    fi
    "$python" -I scripts/build_vldb_figures.py
    "$python" -I scripts/build_vldb_figures.py --preview

    for py in pdffonts pdftoppm latexmk; do
        if ! command -v "$py" >/dev/null; then
            printf 'Required command is unavailable: %s\n' "$py" >&2
            return 1
        fi
    done
    local log="$preview/.drawio_export.log"
    : >"$log"
    stage=$(mktemp -d "$preview/.export.XXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    for name in fig1_teaser_v2 fig2_arch_v2 fig1_teaser_v2_preview; do
        if [[ "$name" == *_preview ]]; then
            source="$preview/$name.drawio"
            target="$preview/$name.pdf"
        else
            source="$v2/src/$name.drawio"
            target="$v2/$name.pdf"
        fi
        export_v2_pdf "$source" "$stage/$name.pdf" "$log"
        check_v2_fonts "$stage/$name.pdf" "$target"
        pdftoppm -png -r 150 -singlefile "$stage/$name.pdf" "$stage/$name"
    done
    mv "$stage/fig1_teaser_v2.pdf" "$stage/fig2_arch_v2.pdf" "$v2/"
    mv "$stage/fig1_teaser_v2_preview.pdf" "$stage/"*.png "$preview/"
    print_v2_check "$preview"
)

if [[ "${1-}" == "--figures-v2" ]]; then
    figures_v2
    exit
fi

page_limit=12
mkdir -p build output/pdf

if ! latexmk -norc -pdf -synctex=1 -interaction=nonstopmode -halt-on-error \
    -file-line-error -recorder -pdflatex='pdflatex -no-shell-escape %O %S' \
    -outdir=build main.tex >build/latexmk.log 2>&1; then
    tail -n 45 build/latexmk.log >&2
    exit 1
fi

content_page=$(sed -nE 's/^\\newlabel\{vldb:content-end\}\{\{[^}]*\}\{([0-9]+)\}.*/\1/p' build/main.aux)
if [[ ! "$content_page" =~ ^[1-9][0-9]*$ ]]; then
    echo "Unable to locate the last non-reference content page." >&2
    exit 1
fi
if (( content_page > page_limit )); then
    echo "Non-reference content ends on page $content_page, exceeding the $page_limit-page limit." >&2
    exit 1
fi

cp build/main.pdf output/pdf/memtrace-vldb2027-draft.pdf
printf 'Non-reference content ends on page %s (limit %s).\n' "$content_page" "$page_limit"
printf '%s\n' 'output/pdf/memtrace-vldb2027-draft.pdf'
