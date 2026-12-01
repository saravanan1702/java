import { CheckCircle2, Circle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/states";

interface Props {
  title: string;
  phase: number;
  summary: string;
  will: string[];
  ready: string[];
  note?: string;
}

/** A page that exists in the navigation but is delivered in a later phase. It shows what is
 *  planned and what already exists in the backend - and deliberately has no controls and no
 *  sample numbers, so nothing here can be mistaken for real trading data. */
export function PhasePlaceholder({ title, phase, summary, will, ready, note }: Props) {
  return (
    <>
      <PageHeader title={title} description={summary} actions={<Badge variant="warning">Planned · Phase {phase}</Badge>} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>What this page will do</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-col gap-2 text-sm">
              {will.map((item) => (
                <li key={item} className="flex gap-2">
                  <Circle className="mt-1 size-3 shrink-0 text-muted-foreground" aria-hidden />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Already in place</CardTitle>
            <CardDescription>Backend foundations this page will build on.</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="flex flex-col gap-2 text-sm">
              {ready.map((item) => (
                <li key={item} className="flex gap-2">
                  <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-gain" aria-hidden />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
            {note && <p className="mt-4 border-t pt-3 text-xs text-muted-foreground">{note}</p>}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
