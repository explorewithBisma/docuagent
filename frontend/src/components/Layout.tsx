import { NavLink, Outlet } from 'react-router'

const LINKS = [
  { to: '/', label: 'Home', end: true },
  { to: '/documents', label: 'Documents', end: false },
  { to: '/upload', label: 'Upload', end: false },
  { to: '/agent', label: 'Agent', end: false },
]

export default function Layout() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        {/* flex-wrap: on a narrow screen the links drop onto a second line under the logo instead of running off the edge (nothing changes on desktop) */}
        <nav className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-1 px-4 py-3" aria-label="Main">
          <span className="text-lg font-semibold">📄 DocuAgent</span>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {LINKS.map(({ to, label, end }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    `rounded px-2 py-1 text-sm ${isActive ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'}`
                  }
                >
                  {label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      {/* break-words (inherited by everything below): a very long word with no spaces, e.g. a filename or an extracted value, wraps instead of stretching the page */}
      <main className="mx-auto max-w-6xl px-4 py-8 break-words">
        <Outlet />
      </main>
    </div>
  )
}
