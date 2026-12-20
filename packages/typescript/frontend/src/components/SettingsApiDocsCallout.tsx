import { Fragment } from 'react';
import { ExternalLink } from 'lucide-react';

import { fastApiHref } from '@/utils/api';

/** The API's own documentation, served by the backend (FastAPI). */
const API_DOCS = [
  { label: 'Swagger UI', path: 'docs', hint: 'Interactive: try the API from the browser' },
  { label: 'ReDoc', path: 'redoc', hint: 'Read-only, easier to browse' },
  { label: 'OpenAPI schema', path: 'openapi.json', hint: 'The schema to give a tool such as Postman' },
];

/** Links to the API reference, at the foot of every settings page. Plain links: these pages are the
 * backend's, not routes of this app. Each link's address is in its tooltip. */
export function SettingsApiDocsCallout() {
  return (
    <div className="rounded-lg border border-border bg-muted/30 p-4 text-sm">
      <p className="text-muted-foreground">
        API reference:{' '}
        {API_DOCS.map((doc, index) => {
          const href = fastApiHref(doc.path);
          return (
            <Fragment key={doc.path}>
              {index > 0 ? <span aria-hidden> · </span> : null}
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                title={`${doc.hint}: ${href}`}
                className="inline-flex items-center gap-1 text-primary hover:underline"
              >
                {doc.label}
                <ExternalLink className="size-3.5 shrink-0" aria-hidden />
              </a>
            </Fragment>
          );
        })}
      </p>
    </div>
  );
}
