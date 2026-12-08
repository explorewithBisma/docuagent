import Markdown, { type Components } from 'react-markdown'
import { isWebUrl } from '../../lib/safeUrl'

const BLOCK = 'mt-2 first:mt-0'

/** How each Markdown element looks (Tailwind's reset removes list bullets and heading sizes). Headings stay body-sized so a reply never shouts. */
const components: Components = {
  p: ({ children }) => <p className={BLOCK}>{children}</p>,
  ul: ({ children }) => <ul className={`${BLOCK} list-disc space-y-1 pl-5`}>{children}</ul>,
  ol: ({ children }) => <ol className={`${BLOCK} list-decimal space-y-1 pl-5`}>{children}</ol>,
  li: ({ children }) => <li className="min-w-0">{children}</li>,
  h1: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  h2: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  h3: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  h4: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  h5: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  h6: ({ children }) => <p className={`${BLOCK} font-semibold`}>{children}</p>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  blockquote: ({ children }) => <blockquote className={`${BLOCK} border-l-2 border-slate-300 pl-3 text-slate-600`}>{children}</blockquote>,
  code: ({ children }) => <code className="rounded bg-slate-100 px-1 text-[0.9em] break-words">{children}</code>,
  pre: ({ children }) => <pre className={`${BLOCK} rounded bg-slate-100 p-2 text-sm break-words whitespace-pre-wrap`}>{children}</pre>,
  // a link opens in a new tab and only if it is http(s); anything else is shown as its plain text, not clickable
  a: ({ href, children }) =>
    isWebUrl(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer" className="text-blue-700 underline break-all">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  // an image would make the browser fetch an address the model chose (a way to leak or track): show its description instead
  img: ({ alt }) => <span>{alt ?? ''}</span>,
}

/** An agent reply as Markdown. Safe by construction: there is no rehype-raw, so raw HTML in the text is never turned into elements (react-markdown shows it as
 *  literal text), links are limited to http(s), and images are not loaded. Used ONLY for the agent's own replies; everything that comes from a document or
 *  from the user stays plain text. */
export default function AgentMarkdown({ text }: { text: string }) {
  return (
    <div className="min-w-0 break-words">
      <Markdown components={components}>{text}</Markdown>
    </div>
  )
}
