import { useQuery } from '@tanstack/react-query';
import { Navigate, Route, Routes } from 'react-router-dom';
import { api } from './api/client';
import { Layout } from './components/Layout';
import { ContainerDetailPage } from './pages/ContainerDetailPage';
import { AttentionPage } from './pages/AttentionPage';
import { JobsPage } from './pages/JobsPage';
import { MediaPage } from './pages/MediaPage';
import { OsuBackupPage } from './pages/OsuBackupPage';
import { OverviewPage } from './pages/OverviewPage';
import { ServicesPage } from './pages/ServicesPage';
import { SettingsPage } from './pages/SettingsPage';
import { SkillsPage } from './pages/SkillsPage';
import { StackPage } from './pages/StackPage';

function OsuRoute(): React.ReactElement {
  const uiConfig = useQuery({
    queryKey: ['ui-config'],
    queryFn: api.uiConfig,
    staleTime: Infinity,
  });
  if (uiConfig.data?.osu_enabled === false) {
    return <Navigate to="/" replace />;
  }
  return <OsuBackupPage />;
}

export function App(): React.ReactElement {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/stacks/:project" element={<StackPage />} />
        <Route path="/containers/:id" element={<ContainerDetailPage />} />
        <Route path="/attention" element={<AttentionPage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/media" element={<MediaPage />} />
        <Route path="/osu" element={<OsuRoute />} />
        <Route path="/skills" element={<SkillsPage />} />
        <Route path="/services" element={<ServicesPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<OverviewPage />} />
      </Route>
    </Routes>
  );
}
