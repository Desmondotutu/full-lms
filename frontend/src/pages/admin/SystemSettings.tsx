/**
 * System Settings Page (D3/D5 admin configuration)
 * Allows system admins to configure D3/D5 decisions via the UI.
 */

import { useState, useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { systemSettingsApi, type SystemSettings, type UpdateSettingsPayload } from '@/api/systemSettings';

export function SystemSettings() {
  const queryClient = useQueryClient();
  const [formData, setFormData] = useState<Partial<SystemSettings>>({});
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saving' | 'success' | 'error'>('idle');
  const [errorMessage, setErrorMessage] = useState<string>('');

  const { data, isLoading, error } = useQuery<SystemSettings>({
    queryKey: ['system-settings'],
    queryFn: () => systemSettingsApi.list(),
  });

  useEffect(() => {
    if (data) {
      setFormData(data);
    }
  }, [data]);

  const mutation = useMutation({
    mutationFn: (payload: UpdateSettingsPayload) => systemSettingsApi.update(payload),
    onSuccess: () => {
      setSaveStatus('success');
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      setTimeout(() => setSaveStatus('idle'), 2000);
    },
    onError: (err: any) => {
      setSaveStatus('error');
      setErrorMessage(err?.response?.data?.errors?.course_map_covered_rule || 'Failed to save settings');
      setTimeout(() => {
        setSaveStatus('idle');
        setErrorMessage('');
      }, 4000);
    },
  });

  const handleChange = (key: string, field: string, value: any) => {
    setFormData((prev) => ({
      ...prev,
      [key]: {
        ...(prev[key as keyof SystemSettings] as object),
        [field]: value,
      },
    }));
  };

  const handleSave = () => {
    setSaveStatus('saving');
    mutation.mutate({ settings: formData });
  };

  if (isLoading) {
    return (
      <div className="card">
        <div className="p-6 text-center text-neutral-500">Loading settings...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="card">
        <div className="p-6 text-center text-error-600">Failed to load settings</div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Course Map Settings */}
      <section className="card">
        <div className="px-6 py-4 border-b border-neutral-100">
          <h2 className="text-sm font-semibold text-neutral-900">Course Map Settings (D5)</h2>
          <p className="text-xs text-neutral-500 mt-1">
            Controls how the system determines if a module is "covered" for students.
          </p>
        </div>
        <div className="p-6 space-y-4">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-2">
              Covered Rule
            </label>
            <select
              value={formData.course_map_covered_rule?.rule || ''}
              onChange={(e) => handleChange('course_map_covered_rule', 'rule', e.target.value)}
              className="block w-full rounded border-neutral-300 text-sm"
            >
              <option value="content_completed_and_graded_submitted">
                Option A: Content completed + graded item submitted
              </option>
              <option value="content_viewed_only">
                Option B: Content viewed only
              </option>
              <option value="content_completed_and_graded_passed">
                Option C: Content completed + graded item passed (70%)
              </option>
            </select>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.course_map_covered_rule?.description || 'Default: Option A'}
            </p>
          </div>
        </div>
      </section>

      {/* Workflow Settings */}
      <section className="card">
        <div className="px-6 py-4 border-b border-neutral-100">
          <h2 className="text-sm font-semibold text-neutral-900">Workflow Settings (D3)</h2>
          <p className="text-xs text-neutral-500 mt-1">
            Controls who can author workflow templates and whether custom events are allowed.
          </p>
        </div>
        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-2">
              Workflow Authoring Roles
            </label>
            <div className="space-y-2">
              {[
                { value: 'platform_admin', label: 'Platform Admin' },
                { value: 'head_of_training', label: 'Head of Training' },
                { value: 'quality_manager', label: 'Quality Manager' },
              ].map(({ value, label }) => (
                <label key={value} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={(formData.workflow_authoring_roles?.roles || []).includes(value)}
                    onChange={(e) => {
                      const roles = formData.workflow_authoring_roles?.roles || [];
                      const newRoles = e.target.checked
                        ? [...roles, value]
                        : roles.filter((r) => r !== value);
                      handleChange('workflow_authoring_roles', 'roles', newRoles);
                    }}
                    className="rounded border-neutral-300"
                  />
                  <span className="text-sm text-neutral-700">{label}</span>
                </label>
              ))}
            </div>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.workflow_authoring_roles?.description || 'Default: Platform Admin, Head of Training, Quality Manager'}
            </p>
          </div>

          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-2">
              Allow Custom Workflow Events
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={formData.workflow_custom_events_allowed?.allowed || false}
                onChange={(e) =>
                  handleChange('workflow_custom_events_allowed', 'allowed', e.target.checked)
                }
                className="rounded border-neutral-300"
              />
              <span className="text-sm text-neutral-700">
                Allow custom templates to define NEW workflow events
              </span>
            </label>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.workflow_custom_events_allowed?.description || 'Default: false (closed KNOWN_EVENTS vocabulary)'}
            </p>
          </div>
        </div>
      </section>

      {/* D8: Virtual Classroom Phasing */}
      <section className="card">
        <div className="px-6 py-4 border-b border-neutral-100">
          <h2 className="text-sm font-semibold text-neutral-900">Virtual Classroom Settings (D8)</h2>
          <p className="text-xs text-neutral-500 mt-1">
            Controls whether virtual classroom features are enabled in the system.
          </p>
        </div>
        <div className="p-6 space-y-4">
          <div>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={formData.virtual_classroom_enabled?.enabled || false}
                onChange={(e) =>
                  handleChange('virtual_classroom_enabled', 'enabled', e.target.checked)
                }
                className="rounded border-neutral-300"
              />
              <span className="text-sm text-neutral-700">
                Enable virtual classroom features
              </span>
            </label>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.virtual_classroom_enabled?.description || 'Default: false (phased out for live classes)'}
            </p>
          </div>
        </div>
      </section>

      {/* D1/D2: Migration Mode */}
      <section className="card">
        <div className="px-6 py-4 border-b border-neutral-100">
          <h2 className="text-sm font-semibold text-neutral-900">Migration Settings (D1/D2)</h2>
          <p className="text-xs text-neutral-500 mt-1">
            Controls how the system handles Blackboard data migration.
          </p>
        </div>
        <div className="p-6 space-y-4">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-2">
              Migration Mode
            </label>
            <select
              value={formData.migration_mode?.mode || 'start_fresh'}
              onChange={(e) => handleChange('migration_mode', 'mode', e.target.value)}
              className="block w-full rounded border-neutral-300 text-sm"
            >
              <option value="start_fresh">
                Start Fresh (recommended for a new institution)
              </option>
              <option value="import_historical">
                Import Historical Data (for migration from Blackboard)
              </option>
            </select>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.migration_mode?.description || 'Default: start_fresh'}
            </p>
          </div>
        </div>
      </section>

      {/* D9: Blackboard Parity Features */}
      <section className="card">
        <div className="px-6 py-4 border-b border-neutral-100">
          <h2 className="text-sm font-semibold text-neutral-900">Blackboard Parity Features (D9)</h2>
          <p className="text-xs text-neutral-500 mt-1">
            Enable or disable features to match Blackboard functionality.
          </p>
        </div>
        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-2">
              Active Parity Features
            </label>
            <div className="space-y-2">
              {[
                { value: 'grade_center_parity', label: 'Grade Center Parity' },
                { value: 'student_progress_tracking', label: 'Student Progress Tracking' },
                { value: 'course_copy', label: 'Course Copy' },
                { value: 'smart_notifications', label: 'Smart Notifications' },
              ].map(({ value, label }) => (
                <label key={value} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={(formData.blackboard_parity_features?.features || []).includes(value)}
                    onChange={(e) => {
                      const features = formData.blackboard_parity_features?.features || [];
                      const newFeatures = e.target.checked
                        ? [...features, value]
                        : features.filter((f) => f !== value);
                      handleChange('blackboard_parity_features', 'features', newFeatures);
                    }}
                    className="rounded border-neutral-300"
                  />
                  <span className="text-sm text-neutral-700">{label}</span>
                </label>
              ))}
            </div>
            <p className="text-xs text-neutral-500 mt-2">
              {formData.blackboard_parity_features?.description || 'Default: no features enabled'}
            </p>
          </div>
        </div>
      </section>

      {/* Save Button */}
      <div className="flex items-center gap-4">
        <button
          onClick={handleSave}
          disabled={saveStatus === 'saving'}
          className="btn btn-primary disabled:opacity-50"
        >
          {saveStatus === 'saving' ? 'Saving...' : 'Save Settings'}
        </button>
        {saveStatus === 'success' && (
          <span className="text-sm text-success-600">Settings saved successfully!</span>
        )}
        {saveStatus === 'error' && (
          <span className="text-sm text-error-600">{errorMessage}</span>
        )}
      </div>
    </div>
  );
}
