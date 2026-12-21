"use client";

import { useState, ReactNode, useEffect, useLayoutEffect, useCallback } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useRouter } from '@/utils/appRouter';
import { useAppSession } from '@/contexts/AppSessionContext';
import AuthButton from '@/components/AuthButton';
import UserMenu from '@/components/UserMenu';
import PDFViewerControls from '@/components/PDFViewerControls';
import TeamSwitcher from './TeamSwitcher';
import { useTeam } from '@/contexts/TeamContext';
import {
  Menu,
  LayoutDashboard,
  FileText,
  FolderOpen,
  Tag,
  Braces,
  MessageSquareText,
  ClipboardList,
  GitBranch,
  Library,
  Search as SearchIcon,
  Settings,
} from 'lucide-react';
import TourGuide from '@/components/TourGuide';
import LicenseBanner from '@/components/LicenseBanner';
import { NavLinkItem, type NavItem } from '@/components/NavLinkItem';
import { SettingsNav } from '@/components/SettingsNav';
import { appName } from '@/config/branding';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { isSysAdmin } from '@/utils/roles';
import { lastAppPath, rememberPath } from '@/utils/navMemory';

import type { DocSidebarTab } from '@/utils/docPageUrl';

export interface PDFViewerControlsType {
  showRightPanel: boolean;
  setShowRightPanel: React.Dispatch<React.SetStateAction<boolean>>;
  showPdfPanel: boolean;
  setShowPdfPanel: React.Dispatch<React.SetStateAction<boolean>>;
  isSmallScreen?: boolean;
  rightPanelTab?: DocSidebarTab;
}

declare global {
  interface Window {
    pdfViewerControls?: PDFViewerControlsType;
  }
}

interface LayoutProps {
  children: ReactNode;
}

const Layout: React.FC<LayoutProps> = ({ children }) => {
  const { currentTeam, teams } = useTeam();

  const [open, setOpen] = useState(true);

  const { session, status } = useAppSession();
  const router = useRouter();
  const { pathname, search } = useLocation();
  const isPDFViewer = pathname.includes('/docs/');
  const [forceUpdate, setForceUpdate] = useState(0);
  const [pdfControls, setPdfControls] = useState<PDFViewerControlsType | null>(null);

  const teamIdForLinks =
    (pathname.match(/^\/teams\/([^/]+)/)?.[1] as string | undefined) ?? currentTeam?.id ?? null;
  const inSettings = pathname === '/settings' || pathname.startsWith('/settings/');
  const settingsTeamId = pathname.match(/^\/settings\/teams\/([^/]+)/)?.[1] ?? null;
  const menuTeamId = settingsTeamId ?? currentTeam?.id ?? null;
  const menuTeam =
    teams.find((team) => team.id === menuTeamId) ??
    (menuTeamId && menuTeamId === currentTeam?.id ? currentTeam : null);

  useEffect(() => {
    rememberPath(pathname, search);
  }, [pathname, search]);

  useLayoutEffect(() => {
    const savedSidebarState = localStorage.getItem('sidebarOpen');
    if (savedSidebarState !== null) {
      setOpen(JSON.parse(savedSidebarState) as boolean);
    }
  }, []);

  const toggleSidebar = useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      localStorage.setItem('sidebarOpen', JSON.stringify(next));
      return next;
    });
  }, []);

  const fileMenuItems: NavItem[] = teamIdForLinks
    ? [
        { text: 'Dashboard', icon: LayoutDashboard, tooltip: 'Dashboard', href: `/teams/${teamIdForLinks}/dashboard` },
        { text: 'Documents', icon: FileText, tooltip: 'Documents', href: `/teams/${teamIdForLinks}/docs` },
        { text: 'Cases', icon: FolderOpen, tooltip: 'Cases', href: `/teams/${teamIdForLinks}/cases` },
        { text: 'Tags', icon: Tag, tooltip: 'Tags', href: `/teams/${teamIdForLinks}/tags` },
        { text: 'Schemas', icon: Braces, tooltip: 'Schemas', href: `/teams/${teamIdForLinks}/schemas` },
        { text: 'Prompts', icon: MessageSquareText, tooltip: 'Prompts', href: `/teams/${teamIdForLinks}/prompts` },
        { text: 'Forms', icon: ClipboardList, tooltip: 'Forms', href: `/teams/${teamIdForLinks}/forms` },
        { text: 'Flows', icon: GitBranch, tooltip: 'Flows', href: `/teams/${teamIdForLinks}/flows` },
        { text: 'Knowledge Bases', icon: Library, tooltip: 'Knowledge Bases', href: `/teams/${teamIdForLinks}/knowledge-bases` },
        { text: 'Search', icon: SearchIcon, tooltip: 'Search', href: `/teams/${teamIdForLinks}/search` },
      ]
    : [
        { text: 'Dashboard', icon: LayoutDashboard, tooltip: 'Dashboard', href: '#' },
        { text: 'Documents', icon: FileText, tooltip: 'Documents', href: '#' },
        { text: 'Cases', icon: FolderOpen, tooltip: 'Cases', href: '#' },
        { text: 'Tags', icon: Tag, tooltip: 'Tags', href: '#' },
        { text: 'Schemas', icon: Braces, tooltip: 'Schemas', href: '#' },
        { text: 'Prompts', icon: MessageSquareText, tooltip: 'Prompts', href: '#' },
        { text: 'Forms', icon: ClipboardList, tooltip: 'Forms', href: '#' },
        { text: 'Flows', icon: GitBranch, tooltip: 'Flows', href: '#' },
        { text: 'Knowledge Bases', icon: Library, tooltip: 'Knowledge Bases', href: '#' },
        { text: 'Search', icon: SearchIcon, tooltip: 'Search', href: '#' },
      ];

  const systemMenuItems: NavItem[] = [
    { text: 'Settings', icon: Settings, tooltip: 'Settings', href: '/settings' },
  ];

  useEffect(() => {
    const handleResize = () => {
      if (window.innerWidth <= 640) {
        const savedState = localStorage.getItem('sidebarOpen');
        if (savedState === null) {
          setOpen(false);
        }
      }
    };

    window.addEventListener('resize', handleResize);
    const timer = setTimeout(handleResize, 0);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('resize', handleResize);
    };
  }, []);

  useEffect(() => {
    const handleControlsChange = () => {
      setForceUpdate((prev) => prev + 1);
    };

    window.addEventListener('pdfviewercontrols', handleControlsChange);
    return () => window.removeEventListener('pdfviewercontrols', handleControlsChange);
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      setPdfControls(window.pdfViewerControls || null);
    }, 0);
    return () => clearTimeout(timer);
  }, [forceUpdate]);

  useEffect(() => {
    if (
      status === 'unauthenticated' &&
      pathname !== '/' &&
      !pathname.startsWith('/auth/') &&
      !pathname.startsWith('/dashboard')
    ) {
      router.push('/auth/signin');
    }
  }, [status, router, pathname]);

  const renderMenuItem = (item: NavItem) => {
    const isPlaceholder = item.href === '#';
    const isSelected = !isPlaceholder && (pathname === item.href || pathname.startsWith(`${item.href}/`));

    return (
      <NavLinkItem
        key={item.text}
        item={item}
        open={open}
        active={isSelected}
        disabled={isPlaceholder}
      />
    );
  };

  return (
    <div className="flex h-screen flex-col">
      {/*
        Shell alignment (matches doc-orchestrator Layout):
        - Burger center and nav icons: 30px from the left (header pl-3 + half of 36px button;
          nav p-2 + link px-3 + half of 20px icon).
        - App title and nav labels start at 54px when the drawer is open.
        - With the drawer closed, title shifts ml-7.5 (30px) so it lines up with main content
          (collapsed nav w-15 + typical page inset).
      */}
      <header className="flex h-14 shrink-0 items-center gap-3 border-b-2 border-primary bg-brand pr-4 pl-3 text-brand-foreground">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="-mr-1.5 size-9 text-brand-foreground hover:bg-brand-foreground/10 hover:text-brand-foreground"
          onClick={toggleSidebar}
          aria-label="Toggle navigation"
        >
          <Menu />
        </Button>
        <Link
          to={session && teamIdForLinks ? `/teams/${teamIdForLinks}/dashboard` : session ? '/dashboard' : '/'}
          className={cn(
            'flex min-w-0 flex-1 items-center text-lg font-semibold transition-[margin]',
            !open && 'ml-7.5',
          )}
        >
          <span className="truncate">{appName}</span>
        </Link>

        <div className="flex shrink-0 items-center gap-2">
          {session ? <TeamSwitcher /> : null}
          {isPDFViewer && pdfControls ? <PDFViewerControls key={forceUpdate} {...pdfControls} /> : null}
          {session ? <UserMenu user={session?.user} /> : <AuthButton />}
        </div>
      </header>

      {status === 'authenticated' ? <LicenseBanner /> : null}

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <nav
          aria-label="Main"
          className={cn(
            'flex h-full shrink-0 flex-col justify-between gap-1 border-r border-border bg-card p-2 transition-[width] duration-300 ease-in-out',
            open ? 'w-56 overflow-hidden' : 'w-15 overflow-visible',
          )}
        >
            {inSettings && status === 'authenticated' ? (
              <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
                <SettingsNav
                  open={open}
                  pathname={pathname}
                  teamId={menuTeamId}
                  teamName={menuTeam?.name ?? null}
                  isSysadmin={isSysAdmin(session)}
                  lastAppPath={lastAppPath()}
                  fallbackTo={currentTeam?.id ? `/teams/${currentTeam.id}/dashboard` : '/dashboard'}
                />
              </div>
            ) : status === 'authenticated' ? (
              <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto">
                {fileMenuItems.map(renderMenuItem)}
              </div>
            ) : (
              <div />
            )}
            {inSettings ? null : <div>{systemMenuItems.map(renderMenuItem)}</div>}
        </nav>

        <main
          className={cn(
            'min-w-0 flex-1 bg-background',
            isPDFViewer
              ? 'flex min-h-0 flex-col overflow-hidden'
              : 'overflow-auto',
          )}
        >
          {children}
        </main>
      </div>

      {status === 'authenticated' ? (
        <TourGuide key={`tour-${session?.user?.email}`} />
      ) : null}
    </div>
  );
};

export default Layout;
