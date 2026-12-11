import { Combobox } from '@base-ui/react/combobox';
import { useEffect, useRef } from 'react';
import { createRoot } from 'react-dom/client';

// shadcn/ui Base Combobox, with Pitwall's shared controls, spacing and colors.
type Project = { id: string; name: string; workspace: string; folder: string };

type PickerProps = {
  projects: Project[];
  dialog: HTMLDialogElement | null;
  onSelect: (project: Project | null) => void;
};

function ProjectPicker({ projects, dialog, onSelect }: PickerProps) {
  const anchor = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (document.activeElement?.id === 'launch-title' && matchMedia('(pointer: fine)').matches) {
      input.current?.focus({ preventScroll: true });
    }
  }, []);

  return (
    <Combobox.Root
      items={projects}
      itemToStringLabel={(item) => item.name}
      itemToStringValue={(item) => item.id}
      filter={(item, query) => query.trim().toLowerCase().split(/\s+/).every(
        (term) => `${item.name} ${item.workspace} ${item.folder}`.toLowerCase().includes(term),
      )}
      onValueChange={(item) => onSelect(item)}
      onInputValueChange={(_, details) => {
        if (details.reason === 'input-change') onSelect(null);
      }}
      openOnInputClick
      autoHighlight
    >
      <div className="project-input" ref={anchor}>
        <span className="search-icon" aria-hidden="true" />
        <Combobox.Input
          ref={input}
          id="launch-project"
          data-slot="combobox-input"
          placeholder="Find a project"
          aria-describedby="launch-project-path"
        />
        <Combobox.Trigger type="button" className="control control-icon control-quiet" aria-label="Show projects">
          <span className="chevron" aria-hidden="true" />
        </Combobox.Trigger>
      </div>
      <Combobox.Portal container={dialog}>
        <Combobox.Positioner anchor={anchor} sideOffset={5} className="project-positioner">
          <Combobox.Popup data-slot="combobox-content" className="project-popup">
            <Combobox.Empty className="metadata project-empty">No matching projects.</Combobox.Empty>
            <Combobox.List data-slot="combobox-list">
              {(item: Project) => (
                <Combobox.Item key={item.id} value={item} data-slot="combobox-item" className="project-option">
                  <span className="lane-copy">
                    <strong>{item.name}</strong>
                    <span className="metadata">{item.folder}</span>
                  </span>
                  {item.workspace !== item.name && <span className="project-workspace">{item.workspace}</span>}
                  <Combobox.ItemIndicator data-slot="project-check" aria-hidden="true">✓</Combobox.ItemIndicator>
                </Combobox.Item>
              )}
            </Combobox.List>
          </Combobox.Popup>
        </Combobox.Positioner>
      </Combobox.Portal>
    </Combobox.Root>
  );
}

export function mountProjectPicker(container: HTMLElement, projects: Project[], onSelect: PickerProps['onSelect']) {
  const root = createRoot(container);
  root.render(<ProjectPicker projects={projects} dialog={container.closest('dialog')} onSelect={onSelect} />);
  return () => root.unmount();
}
