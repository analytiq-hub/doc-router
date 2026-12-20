import { Outlet } from 'react-router-dom';

import Layout from '@/components/Layout';
import FormioProvider from '@/components/FormioProvider';

/** Team chrome; Formio only under team routes (not settings/home). */
export function TeamLayout() {
  return (
    <FormioProvider>
      <Layout>
        <Outlet />
      </Layout>
    </FormioProvider>
  );
}
