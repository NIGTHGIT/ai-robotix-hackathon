import { AlertTriangle, Download, Network } from "lucide-react";
import type { DashboardData } from "../types";
import type { TFunc } from "../i18n";
import { ContingencyBadge, StatusBadge } from "../components/Badge";
import { safeArray } from "../lib/format";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

interface Props {
  data: DashboardData;
  t: TFunc;
  onOpenPaper: (id: string) => void;
}

/** Finds which paper ids are mentioned inside a free-text summary item. */
function papersMentioned(text: string, paperIds: string[]): string[] {
  const low = (text || "").toLowerCase();
  return paperIds.filter((id) => low.includes(id.toLowerCase()));
}

function LinkedItem({ text, paperIds, onOpenPaper }: { text: string; paperIds: string[]; onOpenPaper: (id: string) => void }) {
  const mentioned = papersMentioned(text, paperIds);
  return (
    <li className="text-sm">
      <span>{text}</span>
      {mentioned.length > 0 && (
        <span className="mt-1 flex flex-wrap gap-1.5">
          {mentioned.map((id) => (
            <Button key={id} variant="outline" size="sm" onClick={() => onOpenPaper(id)} className="h-6 rounded-full px-2 font-mono text-[11px]">
              {id} ↗
            </Button>
          ))}
        </span>
      )}
    </li>
  );
}

export function SummaryView({ data, t, onOpenPaper }: Props) {
  const cs = data.collection_summary || {};
  const papers = safeArray(data.papers);
  const paperIds = papers.map((p) => p.paper_id);
  const conflicts = safeArray(cs.conflicting_findings);
  const shared = safeArray(cs.shared_data_studies);
  const further = safeArray(cs.further_evidence_needed);

  const contingencyIds = new Set<string>();
  papers.forEach((p) => {
    if (p.audit_status === "contingency" || data.metrics?.per_paper?.[p.paper_id]?.status === "contingency") {
      contingencyIds.add(p.paper_id);
    }
  });
  const failed = Math.max(data.metrics?.papers_failed ?? 0, contingencyIds.size);
  const hasContingency = failed > 0;

  // Derive a paper x paper adjacency from the free-text shared-data items.
  const pairs = new Map<string, Set<string>>();
  shared.forEach((item) => {
    const ids = papersMentioned(item, paperIds);
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        if (!pairs.has(ids[i])) pairs.set(ids[i], new Set());
        if (!pairs.has(ids[j])) pairs.set(ids[j], new Set());
        pairs.get(ids[i])!.add(ids[j]);
        pairs.get(ids[j])!.add(ids[i]);
      }
    }
  });
  const involved = Array.from(pairs.keys()).sort();
  const hasMatrix = involved.length > 0;
  const hasSummary = conflicts.length > 0 || shared.length > 0 || further.length > 0;

  const listBlock = (title: string, items: string[], emptyText = t("no_data")) => (
    <Card className="gap-3 py-5">
      <CardHeader className="px-5">
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent className="px-5">
        {items.length ? (
          <ul className="list-disc space-y-2 pl-5">
            {items.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} onOpenPaper={onOpenPaper} />)}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">{emptyText}</p>
        )}
      </CardContent>
    </Card>
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold tracking-tight">{t("summary_title")}</h1>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" asChild>
            <a href="/api/export/collection.md"><Download className="size-4" /> {t("download_md")}</a>
          </Button>
          <Button variant="outline" size="sm" asChild>
            <a href="/api/export/collection.json"><Download className="size-4" /> {t("download_json")}</a>
          </Button>
        </div>
      </div>

      {hasContingency && (
        <Alert variant="warning">
          <AlertTriangle className="size-4" aria-hidden="true" />
          <AlertTitle>{t("contingency_run_summary", { failed, total: papers.length })}</AlertTitle>
          <AlertDescription>{t("contingency_run_hint")}</AlertDescription>
        </Alert>
      )}

      {!hasSummary ? (
        <Card className="py-10 text-center">
          <CardContent className="px-6">
            <p className="text-sm font-semibold">{t("summary_empty_title")}</p>
            <p className="mt-1 text-xs text-muted-foreground">{t("summary_empty_body")}</p>
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            {listBlock(t("conflicts_title"), conflicts)}
            {listBlock(t("further_title"), further)}
          </div>

          <Card className="gap-3 py-5">
            <CardHeader className="px-5">
              <CardTitle className="flex items-center gap-1.5 text-base">
                <Network className="size-4 text-primary" aria-hidden="true" /> {t("shared_title")}
              </CardTitle>
              <CardDescription>{t("shared_matrix_caption")}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4 px-5">
              {shared.length ? (
                <>
                  <ul className="list-disc space-y-2 pl-5">
                    {shared.map((x, i) => <LinkedItem key={i} text={x} paperIds={paperIds} onOpenPaper={onOpenPaper} />)}
                  </ul>
                  {hasMatrix ? (
                    <Table className="w-auto">
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("matrix_paper")}</TableHead>
                          {involved.map((id) => (
                            <TableHead key={id} className="font-mono text-[10px]" title={id}>{id.slice(0, 8)}</TableHead>
                          ))}
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {involved.map((row) => (
                          <TableRow key={row}>
                            <TableHead scope="row" className="font-mono text-[11px] font-semibold normal-case" title={row}>{row}</TableHead>
                            {involved.map((col) => (
                              <TableCell key={col} className="text-center">
                                {row === col ? (
                                  <span className="text-muted-foreground/40" aria-hidden="true">·</span>
                                ) : pairs.get(row)?.has(col) ? (
                                  <span className="text-primary" aria-label={`${row} ↔ ${col}`}>●</span>
                                ) : (
                                  <span className="text-muted-foreground/30" aria-hidden="true">○</span>
                                )}
                              </TableCell>
                            ))}
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  ) : (
                    <p className="text-xs text-muted-foreground">{t("matrix_none")}</p>
                  )}
                </>
              ) : (
                <p className="text-sm text-muted-foreground">{t("no_data")}</p>
              )}
            </CardContent>
          </Card>
        </>
      )}

      {papers.length > 0 && (
        <Card className="gap-3 py-5">
          <CardHeader className="px-5">
            <CardTitle className="text-base">{t("nav_collection")}</CardTitle>
          </CardHeader>
          <CardContent className="px-5">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("col_paper")}</TableHead>
                  <TableHead>{t("col_rec")}</TableHead>
                  <TableHead>{t("problems_found")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {papers.map((p) => (
                  <TableRow key={p.paper_id}>
                    <TableCell>
                      <Button variant="link" className="h-auto p-0 font-semibold" onClick={() => onOpenPaper(p.paper_id)}>
                        {p.paper_id}
                      </Button>
                    </TableCell>
                    <TableCell>
                      {contingencyIds.has(p.paper_id) ? <ContingencyBadge t={t} /> : <StatusBadge label={p.recommendation} t={t} kind="recommendation" />}
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary" className="font-mono">{safeArray(p.reporting_gaps?.documented_problems).length}</Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
