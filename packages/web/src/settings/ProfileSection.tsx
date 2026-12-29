import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { updateProfile, type UserResponse } from 'api-client'
import { type SubmitEvent, useState } from 'react'
import { ask, messageOf } from '@/api'
import { meQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { Field, Problem } from '@/ui/Field'

export function ProfileSection() {
  const me = useQuery(meQuery).data
  return me && <ProfileForm me={me} />
}

const interestsOf = (text: string) =>
  text
    .split(',')
    .map((interest) => interest.trim())
    .filter(Boolean)

function ProfileForm({ me }: { me: UserResponse }) {
  const queryClient = useQueryClient()
  const saved = {
    name: me.display_name ?? '',
    affiliation: me.affiliation ?? '',
    interests: (me.research_interests ?? []).join(', '),
  }
  const [typed, setTyped] = useState(saved)
  const save = useMutation({
    mutationFn: () =>
      ask(
        updateProfile({
          // An empty text clears a field, null leaves it as it is.
          body: {
            display_name: typed.name.trim(),
            affiliation: typed.affiliation.trim(),
            research_interests: interestsOf(typed.interests),
          },
        }),
      ),
    onSuccess: (profile) => queryClient.setQueryData(meQuery.queryKey, profile),
  })
  const isChanged =
    typed.name.trim() !== saved.name ||
    typed.affiliation.trim() !== saved.affiliation ||
    interestsOf(typed.interests).join(', ') !== saved.interests

  const field = (name: keyof typeof typed) => ({
    value: typed[name],
    onChange: (event: { target: { value: string } }) => {
      save.reset()
      setTyped({ ...typed, [name]: event.target.value })
    },
  })

  return (
    <form
      onSubmit={(event: SubmitEvent) => {
        event.preventDefault()
        if (isChanged) save.mutate()
      }}
      className="flex flex-col gap-2"
    >
      <p className="pb-2">
        Your handle is <span className="font-mono text-[0.9375rem]">@{me.username}</span>. It
        can’t be changed.
      </p>
      <Field label="Name" maxLength={255} autoComplete="name" {...field('name')} />
      <Field
        label="Affiliation"
        maxLength={200}
        autoComplete="organization"
        placeholder="University, lab or company"
        {...field('affiliation')}
      />
      <Field
        label="Research interests"
        note="With commas between them"
        {...field('interests')}
      />
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      <div className="flex items-center gap-4">
        <Button type="submit" disabled={!isChanged || save.isPending}>
          Save
        </Button>
        <p role="status">{save.isSuccess && !isChanged && 'Saved'}</p>
      </div>
    </form>
  )
}
